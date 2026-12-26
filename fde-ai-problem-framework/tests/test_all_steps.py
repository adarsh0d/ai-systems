import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fde_framework import (
    BusinessOutcome, Canary, CircuitBreaker, CircuitOpen, ClaimPipeline,
    CompensationStack, Decomposition, DependencyTimeout, Document, EvalCase,
    EvalReport, Feedback, FeedbackStore, Field, Forbidden, IdempotencyLedger,
    Metric, NotFound, OutputSchema, PipelineStep, Principal, PromptRegistry,
    Retriever, Role, SchemaError, State, TaskKind, TenantStore, Tool,
    ToolGateway, Tracer, Unauthenticated, VersionRegistry, Workflow,
    fit_context, issue_token, reconcile, redact_pii, retry, select_model,
    verify_token, with_timeout,
)

OP = Principal("op-1", "insurer-a", Role.OPERATOR)
ADMIN = Principal("admin-1", "insurer-a", Role.ADMIN)
VIEWER = Principal("view-1", "insurer-a", Role.VIEWER)
OTHER = Principal("op-2", "insurer-b", Role.OPERATOR)


# 01 outcome
def test_outcome_gap_closed_and_guardrail():
    outcome = BusinessOutcome(
        "Claims Ops", "claim intake",
        Metric("handling_min", "min", baseline=12, target=3),
        guardrail=Metric("error_rate", "ratio", baseline=0.02, target=0.02),
    )
    result = outcome.evaluate(measured=3, guardrail_measured=0.01)
    assert result["gap_closed"] == 1.0 and result["success"]
    assert not outcome.evaluate(measured=2, guardrail_measured=0.05)["success"]


def test_outcome_requires_owner():
    with pytest.raises(ValueError):
        BusinessOutcome("", "x", Metric("m", "u", 10, 5))


# 02 decompose
def test_decomposition_rejects_llm_arithmetic_and_rules_for_text():
    bad = Decomposition([
        PipelineStep("total", TaskKind.LLM, "arithmetic", "model is smart"),
        PipelineStep("parse letter", TaskKind.DETERMINISTIC, "free_text_extraction", "regex"),
    ])
    problems = bad.validate()
    assert any("deterministic" in p for p in problems)
    assert any("brittle" in p for p in problems)
    assert any("human" in p for p in problems)


# 03 boundaries
def test_token_roundtrip_tamper_and_expiry():
    token = issue_token(OP, "secret")
    assert verify_token(token, "secret") == OP
    body, sig = token.split(".")
    forged = bytes.fromhex(body).replace(b"operator", b"admin   ").hex() + "." + sig
    with pytest.raises(Unauthenticated):
        verify_token(forged, "secret")
    with pytest.raises(Unauthenticated):
        verify_token(issue_token(OP, "secret", ttl_seconds=-1), "secret")


def test_tenant_store_cross_tenant_404_and_roles():
    store = TenantStore()
    store.put(OP, "CLM-1", {"amount": 10})
    with pytest.raises(NotFound):
        store.get(OTHER, "CLM-1")
    with pytest.raises(Forbidden):
        store.put(VIEWER, "CLM-2", {})
    with pytest.raises(Forbidden):
        store.delete(OP, "CLM-1")
    store.delete(ADMIN, "CLM-1")


def test_redact_pii():
    text = redact_pii("mail a@b.com account 123456789 card 4111 1111 1111 1111")
    assert "a@b.com" not in text and "123456789" not in text and "4111" not in text


# 04 state machine checkpoint
def test_workflow_checkpoint_restore_keeps_idempotency():
    workflow = Workflow("t", "c")
    workflow.transition(State.VALIDATED)
    workflow.execute_once("pay-1", lambda: None)
    restored = Workflow.restore(workflow.checkpoint())
    assert restored.state is State.VALIDATED
    assert not restored.execute_once("pay-1", lambda: pytest.fail("replayed"))


# 05 AI layer
def test_schema_gate_forbids_unknown_and_wrong_types():
    schema = OutputSchema({"amount": Field(float), "name": Field(str)})
    assert schema.validate({"amount": 5, "name": "A"})["amount"] == 5.0
    with pytest.raises(SchemaError):
        schema.validate({"amount": 5, "name": "A", "tenant_id": "x"})
    with pytest.raises(SchemaError):
        schema.validate({"amount": "5", "name": "A"})


def test_prompt_versions_and_context_budget():
    prompts = PromptRegistry()
    assert prompts.register("extract", "v1 {document}") == 1
    assert prompts.register("extract", "v2 {document}") == 2
    assert prompts.render("extract", version=1, document="d") == "v1 d"
    assert fit_context(["aaaa", "bbbb", "cccc"], max_chars=9) == "aaaa\nbbbb"


def test_retrieval_never_crosses_tenant():
    retriever = Retriever([
        Document("a1", "insurer-a", "water damage invoice limit"),
        Document("b1", "insurer-b", "water damage invoice limit secret"),
    ])
    hits = retriever.search("insurer-a", "water damage invoice")
    assert [doc.doc_id for doc, _ in hits] == ["a1"]
    assert select_model("extraction").name == "small"
    assert select_model("adjudication", high_risk=True).name == "large"


# 06 control
def test_tool_gateway_allowlist_schema_and_approval_binding():
    gateway = ToolGateway()
    paid = []
    gateway.register(Tool(
        "pay", lambda case_id, amount: paid.append(amount) or {"ok": True},
        OutputSchema({"case_id": Field(str), "amount": Field(float)}),
        side_effecting=True, approval_threshold=1000,
    ))
    with pytest.raises(Forbidden):
        gateway.call(OP, "delete_everything", {})
    with pytest.raises(Forbidden):
        gateway.call(OP, "pay", {"case_id": "c", "amount": "lots"})
    with pytest.raises(Forbidden):  # above threshold, no approval
        gateway.call(OP, "pay", {"case_id": "c", "amount": 2000.0})
    gateway.approve("pay", {"case_id": "c", "amount": 2000.0}, ADMIN)
    with pytest.raises(Forbidden):  # approval is bound to the exact payload
        gateway.call(OP, "pay", {"case_id": "c", "amount": 3000.0})
    assert gateway.call(OP, "pay", {"case_id": "c", "amount": 2000.0}) == {"ok": True}
    with pytest.raises(Forbidden):  # approval cannot be reused
        gateway.call(OP, "pay", {"case_id": "c", "amount": 2000.0})
    assert paid == [2000.0]


# 07 failures
def test_retry_timeout_breaker_ledger_compensation_reconcile():
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    assert retry(flaky, attempts=3, sleep=lambda _: None) == "ok"
    with pytest.raises(DependencyTimeout):
        with_timeout(lambda: time.sleep(0.2), timeout_seconds=0.01)

    breaker = CircuitBreaker(failure_threshold=2, reset_seconds=60)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            breaker.call(lambda: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(CircuitOpen):
        breaker.call(lambda: "never runs")

    ledger = IdempotencyLedger()
    assert ledger.execute("k", lambda: 42) == (42, True)
    assert ledger.execute("k", lambda: 99) == (42, False)

    undone = []
    stack = CompensationStack()
    stack.record("reserve", lambda: undone.append("reserve"))
    stack.record("charge", lambda: undone.append("charge"))
    assert stack.compensate() == ["charge", "reserve"] and undone == ["charge", "reserve"]

    assert reconcile({"a": 10.0, "b": 5.0}, {"a": 10.0, "b": 4.0}) == [
        {"key": "b", "expected": 5.0, "actual": 4.0}
    ]


# 09 observability
def test_tracer_spans_cost_and_logs_share_correlation_id():
    tracer = Tracer()
    cid = tracer.new_correlation_id()
    with tracer.span("extract", cid):
        pass
    tracer.log(cid, "done")
    tracer.increment("claims.approved")
    assert tracer.record_model_cost(1000, 0.001) == pytest.approx(0.001)
    assert len(tracer.trace(cid)) == 1
    assert cid in tracer.logs_json()
    assert tracer.summary()["counters"] == {"claims.approved": 1}


# 10 improvement
def test_feedback_regression_gate_and_canary_rollback():
    store = FeedbackStore()
    store.record(Feedback("c1", "human_review", "approved", "verified"))
    store.record(Feedback("c2", "approved", "approved", "fine"))
    assert store.override_rate == 0.5
    cases = store.to_eval_cases({"c1": {"x": 1}}, {"approved": set()})
    assert cases == [EvalCase("feedback-c1", {"x": 1}, frozenset())]

    registry = VersionRegistry()
    registry.register("v1", eval_score=1.0)
    worse = EvalReport(passed=["a"], failed={"b": {}})
    allowed, _ = registry.regression_gate("v2", worse)
    assert not allowed
    allowed, _ = registry.regression_gate("v2", EvalReport(passed=["a", "b"]))
    assert allowed

    canary = Canary("v2", traffic_share=0.05, max_error_rate=0.02)
    assert "rolled back" in canary.observe(requests=100, errors=10)
    assert canary.traffic_share == 0.0


# End-to-end pipeline
def test_pipeline_flagged_clean_payment_and_evals():
    pipeline = ClaimPipeline()
    flagged = pipeline.process(
        OP, "CLM-1", "Claimant: Priya S. Verma Amount: $4200 Incident: leak",
        name_on_id="Priya Sharma", has_invoice=True)
    assert flagged["decision"] == "human_review"
    assert flagged["flags"] == ["name_mismatch"]
    assert flagged["policy_citations"] == ["policy-1"]  # never insurer-b docs
    with pytest.raises(ValueError):
        pipeline.pay(OP, "CLM-1", 4200.0)  # not approved

    clean = pipeline.process(
        OP, "CLM-2", "Claimant: A Rao Amount: $900 Incident: pipe",
        name_on_id="A Rao", has_invoice=True)
    assert clean["decision"] == "approved" and clean["flags"] == []
    assert pipeline.pay(OP, "CLM-2", 900.0)["executed_now"]
    assert not pipeline.pay(OP, "CLM-2", 900.0)["executed_now"]  # replay
    assert len(pipeline.payments) == 1
    assert pipeline.golden_evals().summary() == "4/4 evals passed"
    assert pipeline.checklist().ready()
