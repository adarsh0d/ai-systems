"""End-to-end reference pipeline: insurance claim intake, all 10 steps.

This is the worked system the framework describes — outcome, decomposition,
boundaries, state machine, AI extraction, controlled tools, failure
handling, evals, observability and the improvement loop wired together.
The FastAPI service in ``app.py`` exposes exactly this pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .ai_layer import (
    Document,
    Field,
    OutputSchema,
    PromptRegistry,
    Retriever,
    extract_fields,
    select_model,
)
from .boundaries import Principal, Role, TenantStore, redact_pii
from .checklist import STEPS, Checklist
from .control import Tool, ToolGateway
from .decompose import Decomposition, PipelineStep, TaskKind
from .evals import EvalCase, run_evals
from .failures import CircuitBreaker, IdempotencyLedger, retry
from .improvement import Feedback, FeedbackStore
from .observability import Tracer
from .outcome import BusinessOutcome, Metric
from .state_machine import State, Workflow

CLAIM_SCHEMA = OutputSchema({
    "claimant": Field(str),
    "amount": Field(float),
    "incident": Field(str),
    "confidence": Field(float),
})
POLICY_LIMIT = 5000.0
APPROVAL_THRESHOLD = 1000.0


def outcome() -> BusinessOutcome:
    return BusinessOutcome(
        workflow_owner="Claims Operations",
        automated_work="first-pass claim intake: extraction, checks, routing",
        metric=Metric("handling_time_minutes", "min", baseline=12.0, target=3.0),
        guardrail=Metric("wrong_decision_rate", "ratio", baseline=0.02, target=0.02),
    )


def decomposition() -> Decomposition:
    return Decomposition([
        PipelineStep("verify identity + tenant", TaskKind.DETERMINISTIC, "authorization",
                     "identity is never a model judgement"),
        PipelineStep("extract claim fields", TaskKind.LLM, "free_text_extraction",
                     "unstructured documents"),
        PipelineStep("policy checks", TaskKind.DETERMINISTIC, "policy_decision",
                     "limits and mismatches are rules"),
        PipelineStep("pay claim", TaskKind.DETERMINISTIC, "payment",
                     "side effect behind approval + idempotency"),
        PipelineStep("adjudicate flagged claim", TaskKind.HUMAN, "judgement",
                     "a person owns contested decisions"),
    ])


def check_claim(extracted: dict, *, name_on_id: str, has_invoice: bool) -> set[str]:
    flags: set[str] = set()
    if extracted["claimant"].lower() != name_on_id.lower():
        flags.add("name_mismatch")
    if extracted["amount"] > POLICY_LIMIT:
        flags.add("over_policy_limit")
    if not has_invoice:
        flags.add("missing_invoice")
    if extracted["confidence"] < 0.7:
        flags.add("low_confidence")
    return flags


@dataclass
class ClaimPipeline:
    store: TenantStore = field(default_factory=TenantStore)
    tracer: Tracer = field(default_factory=Tracer)
    feedback: FeedbackStore = field(default_factory=FeedbackStore)
    ledger: IdempotencyLedger = field(default_factory=IdempotencyLedger)
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    payments: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.prompts = PromptRegistry()
        self.prompts.register(
            "extract",
            "Extract claimant, amount, incident and confidence as JSON "
            "from this claim document:\n{document}",
        )
        self.gateway = ToolGateway()
        self.gateway.register(Tool(
            name="pay_claim",
            handler=self._pay,
            args_schema=OutputSchema({"case_id": Field(str), "amount": Field(float)}),
            minimum_role=Role.OPERATOR,
            side_effecting=True,
            approval_threshold=APPROVAL_THRESHOLD,
        ))
        self.retriever = Retriever([
            Document("policy-1", "insurer-a",
                     "Water damage claims up to 5000 are covered with an invoice."),
            Document("policy-2", "insurer-b",
                     "Insurer B secret policy: never visible to insurer A."),
        ])

    def _pay(self, case_id: str, amount: float) -> dict:
        payment = {"case_id": case_id, "amount": amount}
        self.payments.append(payment)
        return {"paid": payment}

    def checklist(self) -> Checklist:
        checklist = Checklist()
        for step in STEPS:
            for item in step.evidence:
                checklist.provide(step.number, item)
        return checklist

    def process(self, principal: Principal, case_id: str, document_text: str,
                *, name_on_id: str, has_invoice: bool) -> dict:
        """Run one claim through boundaries -> extraction -> checks -> routing."""
        correlation_id = self.tracer.new_correlation_id()
        workflow = Workflow(principal.tenant_id, case_id, correlation_id=correlation_id)

        with self.tracer.span("validate", correlation_id):
            principal.require(Role.OPERATOR)
            self.store.put(principal, case_id, {"status": "received"})
            workflow.transition(State.VALIDATED, "identity + tenant checked")

        redacted = redact_pii(document_text)  # step 3: before the model
        with self.tracer.span("extract", correlation_id):
            extraction = self.breaker.call(lambda: retry(
                lambda: extract_fields(redacted, CLAIM_SCHEMA, self.prompts),
                attempts=3, backoff_seconds=0.01,
            ))
            choice = select_model("extraction")
            self.tracer.record_model_cost(tokens=800, cost_per_1k_tokens=choice.cost_per_1k_tokens)
            workflow.transition(State.EXTRACTED, f"extractor={extraction.extractor}")

        with self.tracer.span("check", correlation_id):
            flags = check_claim(extraction.fields, name_on_id=name_on_id,
                                has_invoice=has_invoice)
            policy = self.retriever.search(principal.tenant_id, "water damage invoice limit")
            workflow.transition(State.CHECKED, f"flags={sorted(flags)}")

        if flags:
            workflow.transition(State.HUMAN_REVIEW, "flags need a human")
            decision = "human_review"
        else:
            workflow.transition(State.APPROVED, "clean claim, within limit")
            decision = "approved"
        self.tracer.increment(f"claims.{decision}")
        self.tracer.log(correlation_id, "claim_processed", case_id=case_id,
                        decision=decision, flags=sorted(flags))
        self.store.put(principal, case_id, {
            "status": decision, "flags": sorted(flags),
            "extracted": extraction.fields, "checkpoint": workflow.checkpoint(),
        })
        return {
            "case_id": case_id,
            "correlation_id": correlation_id,
            "decision": decision,
            "flags": sorted(flags),
            "extracted": extraction.fields,
            "extractor": extraction.extractor,
            "policy_citations": [doc.doc_id for doc, _ in policy],
            "trace": workflow.trace(),
        }

    def pay(self, principal: Principal, case_id: str, amount: float) -> dict:
        """Controlled, idempotent payment: approval above threshold, paid once."""
        record = self.store.get(principal, case_id)  # 404 across tenants
        if record["status"] != "approved":
            raise ValueError(f"case {case_id} is {record['status']}, not approved")
        result, executed = self.ledger.execute(
            f"pay-{principal.tenant_id}-{case_id}",
            lambda: self.gateway.call(principal, "pay_claim",
                                      {"case_id": case_id, "amount": amount}),
        )
        return {**result, "executed_now": executed}

    def record_feedback(self, case_id: str, system: str, human: str, reason: str) -> None:
        self.feedback.record(Feedback(case_id, system, human, reason))

    def golden_evals(self):
        cases = [
            EvalCase("clean",
                     {"claimant": "A Rao", "amount": 900.0, "incident": "leak",
                      "confidence": 0.95, "_id": "A Rao", "_inv": True},
                     frozenset()),
            EvalCase("name mismatch",
                     {"claimant": "A S Rao", "amount": 900.0, "incident": "leak",
                      "confidence": 0.95, "_id": "A Rao", "_inv": True},
                     frozenset({"name_mismatch"})),
            EvalCase("over limit, no invoice",
                     {"claimant": "A Rao", "amount": 9000.0, "incident": "fire",
                      "confidence": 0.95, "_id": "A Rao", "_inv": False},
                     frozenset({"over_policy_limit", "missing_invoice"})),
            EvalCase("low confidence",
                     {"claimant": "A Rao", "amount": 100.0, "incident": "?",
                      "confidence": 0.4, "_id": "A Rao", "_inv": True},
                     frozenset({"low_confidence"})),
        ]
        return run_evals(cases, lambda p: check_claim(
            p, name_on_id=p["_id"], has_invoice=p["_inv"]))
