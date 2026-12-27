"""Checkpointed agent workflow execution with failure recovery and resume.

Execution model:
- Steps run in order: document -> policy -> risk -> compliance -> brief
  -> decision. The brief step is the Loan Review Copilot surface: cited
  brief + policy-as-code checklist (see app/copilot/).
- Each step has a persistent checkpoint (status, attempts, input hash,
  output, lease + fencing token). Completed checkpoints are reused on
  resume, so finished agents never re-run; a checkpoint is only reused
  when its input hash still matches the payload + dependency outputs.
- Transient step failures retry in-process with backoff; permanent
  failures (or exhausted retries) mark the workflow failed (or
  dead_letter after WORKFLOW_MAX_ATTEMPTS runs) and create a human
  escalation task. Nothing is lost: request, checkpoints, audit, and
  tool executions are all persisted before/after each step.
- Recovery (POST /workflows/{id}/recover, or /resume with a recover
  body) requeues from the first incomplete step. It is idempotent when
  the client supplies an Idempotency-Key, and supports from_step
  invalidation and forced dead-letter/stale recovery.
- A worker that crashes mid-step leaves a running checkpoint with an
  expiring lease; stale processing workflows can be reclaimed, and the
  fencing token stops a zombie worker overwriting the new owner.
"""
from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.agents.compliance_agent import ComplianceAgent
from app.agents.decision_agent import DecisionAgent
from app.agents.document_agent import DocumentAgent
from app.agents.policy_agent import PolicyAgent
from app.agents.risk_agent import RiskAgent
from app.copilot.brief import BriefAgent, brief_version, validate_claims
from app.core.config import ReliabilitySettings
from app.domain.models import (
    AgentFinding,
    ChecklistItem,
    LoanApplication,
    LoanResult,
    RecoverRequest,
    ReviewBrief,
    WorkflowStatus,
)
from app.infrastructure.database import (
    AuditRecord,
    CheckpointRecord,
    HumanTaskRecord,
    OutboxRecord,
    RecoveryAttemptRecord,
    SessionLocal,
    WorkflowRecord,
)
from app.infrastructure.reliability import RetryPolicy, TransientError
from app.rag.service import LoanRagService
from app.runtime.audit import append_audit, verify_chain
from app.runtime.escalation import create_task, evaluate_escalation
from app.runtime.observability import log_event, metrics, record_span
from app.runtime.security import canonical_hash
from app.runtime.state_machine import validate_transition
from app.runtime.tool_definitions import build_tool_gateway
from app.runtime.tools import ToolContext

STEPS = ["document", "policy", "risk", "compliance", "brief", "decision"]
DEPENDENCIES = {
    "document": [],
    "policy": [],
    "risk": [],
    "compliance": ["document"],
    # Brief after policy (and risk/compliance evidence), before decision.
    "brief": ["document", "policy", "risk", "compliance"],
    "decision": ["document", "policy", "risk", "compliance", "brief"],
}


class IdempotencyConflict(Exception):
    pass


class RecoveryNotAllowed(Exception):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class WorkflowService:
    def __init__(self, rag: LoanRagService | None = None,
                 settings: ReliabilitySettings | None = None,
                 agents: dict | None = None, sleep=None):
        self.settings = settings or ReliabilitySettings.from_env()
        self.rag = rag or LoanRagService()
        self.tools = build_tool_gateway(self.rag)
        agents = agents or {}
        self.documents = agents.get("document", DocumentAgent())
        self.policy = agents.get("policy", PolicyAgent(self.rag))
        self.risk = agents.get("risk", RiskAgent())
        self.compliance = agents.get("compliance", ComplianceAgent())
        self.decision = agents.get("decision", DecisionAgent())
        # Same gateway as RAG: primary -> OpenRouter -> extractive.
        self.brief = agents.get("brief", BriefAgent(gateway=self.rag.gateway))
        retry_kwargs = {"sleep": sleep} if sleep is not None else {}
        self._retry = RetryPolicy(
            max_attempts=self.settings.agent_max_attempts,
            base_seconds=self.settings.agent_retry_base_seconds,
            max_seconds=self.settings.agent_retry_max_seconds,
            **retry_kwargs,
        )
        self._injected_failures: set[tuple[str, str]] = set()

    # -- submission -----------------------------------------------------
    def submit(self, application: LoanApplication, tenant_id: str,
               actor_id: str, key: str):
        payload = application.model_dump(mode="json")
        digest = canonical_hash(payload)
        workflow_id = str(uuid.uuid4())
        try:
            with SessionLocal.begin() as session:
                existing = session.execute(
                    select(WorkflowRecord).where(
                        WorkflowRecord.tenant_id == tenant_id,
                        WorkflowRecord.idempotency_key == key,
                    )
                ).scalar_one_or_none()
                if existing:
                    if existing.request_hash != digest:
                        raise IdempotencyConflict(
                            "Idempotency key reused with a different payload.")
                    return existing, False
                record = WorkflowRecord(
                    id=workflow_id, tenant_id=tenant_id,
                    idempotency_key=key, request_hash=digest,
                    application_id=application.application_id,
                    status=WorkflowStatus.QUEUED.value,
                    request_payload=payload,
                )
                session.add(record)
                session.flush()
                for index, step in enumerate(STEPS):
                    session.add(CheckpointRecord(
                        id=str(uuid.uuid4()), workflow_id=workflow_id,
                        tenant_id=tenant_id, step_name=step, step_index=index,
                        status="pending",
                        step_idempotency_key=f"{workflow_id}:{step}",
                    ))
                session.add(OutboxRecord(
                    id=str(uuid.uuid4()), workflow_id=workflow_id,
                    event_type="loan.workflow.submitted",
                    payload={"workflow_id": workflow_id}, status="pending",
                ))
                append_audit(session, workflow_id, tenant_id, actor_id,
                             "workflow.submitted",
                             {"application_id": application.application_id})
            metrics.inc("workflows_submitted_total")
            return record, True
        except IntegrityError:
            with SessionLocal() as session:
                existing = session.execute(
                    select(WorkflowRecord).where(
                        WorkflowRecord.tenant_id == tenant_id,
                        WorkflowRecord.idempotency_key == key,
                    )
                ).scalar_one()
                if existing.request_hash != digest:
                    raise IdempotencyConflict(
                        "Idempotency key reused with a different payload.")
                return existing, False

    # -- execution ------------------------------------------------------
    def _run_step(self, step, application, findings, tenant_id, workflow_id,
                  input_hash) -> AgentFinding:
        if (self.settings.failure_injection_enabled
                and step in self.settings.fail_once_steps
                and (workflow_id, step) not in self._injected_failures):
            self._injected_failures.add((workflow_id, step))
            raise TransientError(f"Injected failure at step {step} (local drill).")
        context = ToolContext(
            tenant_id=tenant_id, agent=step, role="agent",
            workflow_id=workflow_id, actor_id=f"agent:{step}",
            idempotency_prefix=f"{workflow_id}:{step}:{input_hash[:16]}",
        )
        if step == "document":
            return self.documents.run(application, gateway=self.tools, context=context)
        if step == "policy":
            return self.policy.run(application, tenant_id=tenant_id,
                                   gateway=self.tools, context=context)
        if step == "risk":
            return self.risk.run(application, gateway=self.tools, context=context)
        if step == "compliance":
            return self.compliance.run(application, findings["document"])
        if step == "brief":
            return self.brief.run(
                application, findings, tenant_id=tenant_id,
                workflow_tenant_id=tenant_id)
        if step == "decision":
            return self.decision.run([findings[name] for name in DEPENDENCIES["decision"]])
        raise ValueError(f"Unknown step {step}")

    def process(self, workflow_id: str, tenant_id: str,
                worker_id: str | None = None) -> dict:
        worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        with SessionLocal.begin() as session:
            record = session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()
            if not record:
                return {"workflow_id": workflow_id, "status": "not_found"}
            if record.status == WorkflowStatus.PROCESSING.value:
                updated = _aware(record.updated_at)
                stale = updated and (_now() - updated).total_seconds() \
                    >= self.settings.stale_processing_seconds
                if not stale:
                    return {"workflow_id": workflow_id, "status": "processing",
                            "claimed": False}
                append_audit(session, workflow_id, tenant_id, "system",
                             "workflow.stale_reclaimed", {"worker_id": worker_id})
            elif record.status != WorkflowStatus.QUEUED.value:
                return {"workflow_id": workflow_id, "status": record.status,
                        "claimed": False}
            validate_transition("workflow", record.status, "processing")
            record.status = WorkflowStatus.PROCESSING.value
            record.attempt_count = (record.attempt_count or 0) + 1
            record.updated_at = _now()
            attempt = record.attempt_count
            request_hash = record.request_hash
            payload = dict(record.request_payload)
            append_audit(session, workflow_id, tenant_id, "system",
                         "workflow.processing_started",
                         {"attempt": attempt, "worker_id": worker_id})

        application = LoanApplication.model_validate(payload)
        findings: dict[str, AgentFinding] = {}

        for index, step in enumerate(STEPS):
            dependency_hashes = {
                name: canonical_hash(findings[name].model_dump(mode="json"))
                for name in DEPENDENCIES[step]
            }
            input_hash = canonical_hash(
                {"request_hash": request_hash, "step": step,
                 "dependencies": dependency_hashes})

            reused = False
            with SessionLocal.begin() as session:
                checkpoint = session.execute(
                    select(CheckpointRecord).where(
                        CheckpointRecord.workflow_id == workflow_id,
                        CheckpointRecord.step_name == step,
                    )
                ).scalar_one()
                if checkpoint.status == "completed":
                    if checkpoint.input_hash == input_hash and checkpoint.output_payload:
                        findings[step] = AgentFinding.model_validate(
                            checkpoint.output_payload)
                        append_audit(session, workflow_id, tenant_id, "system",
                                     "step.checkpoint_reused", {"step": step})
                        metrics.inc("workflow_steps_total",
                                    {"step": step, "status": "reused"})
                        reused = True
                    else:
                        for later in session.execute(
                            select(CheckpointRecord).where(
                                CheckpointRecord.workflow_id == workflow_id,
                                CheckpointRecord.step_index >= index,
                            )
                        ).scalars():
                            later.status = "pending"
                            later.output_payload = None
                            later.completed_at = None
                            later.lease_owner = None
                            later.lease_expires_at = None
                            later.updated_at = _now()
                        append_audit(session, workflow_id, tenant_id, "system",
                                     "step.checkpoint_invalidated", {"step": step})
                        checkpoint = session.execute(
                            select(CheckpointRecord).where(
                                CheckpointRecord.workflow_id == workflow_id,
                                CheckpointRecord.step_name == step,
                            )
                        ).scalar_one()
                if not reused:
                    if checkpoint.status == "running":
                        lease = _aware(checkpoint.lease_expires_at)
                        if lease and lease > _now() \
                                and checkpoint.lease_owner != worker_id:
                            return {"workflow_id": workflow_id,
                                    "status": "processing", "claimed": False,
                                    "step_in_progress": step}
                    checkpoint.status = "running"
                    checkpoint.input_hash = input_hash
                    checkpoint.lease_owner = worker_id
                    checkpoint.lease_expires_at = _now() + timedelta(
                        seconds=self.settings.step_lease_seconds)
                    checkpoint.fencing_token = (checkpoint.fencing_token or 0) + 1
                    fencing_token = checkpoint.fencing_token
                    checkpoint.updated_at = _now()
                    append_audit(session, workflow_id, tenant_id, "system",
                                 "step.started", {"step": step, "attempt": attempt})
            if reused:
                continue

            started = time.monotonic()

            def attempt_step(step=step, input_hash=input_hash):
                with SessionLocal.begin() as session:
                    checkpoint = session.execute(
                        select(CheckpointRecord).where(
                            CheckpointRecord.workflow_id == workflow_id,
                            CheckpointRecord.step_name == step,
                        )
                    ).scalar_one()
                    checkpoint.attempt_count = (checkpoint.attempt_count or 0) + 1
                    checkpoint.updated_at = _now()
                return self._run_step(step, application, findings, tenant_id,
                                      workflow_id, input_hash)

            def on_retry(failed_attempt, exc, delay, step=step):
                metrics.inc("workflow_step_retries_total", {"step": step})
                with SessionLocal.begin() as session:
                    append_audit(session, workflow_id, tenant_id, "system",
                                 "step.retry_scheduled",
                                 {"step": step, "failed_attempt": failed_attempt,
                                  "error_type": type(exc).__name__,
                                  "delay_seconds": round(delay, 3)})

            try:
                finding = self._retry.run(attempt_step, on_retry=on_retry)
            except Exception as exc:
                duration_ms = (time.monotonic() - started) * 1000
                return self._fail_workflow(
                    workflow_id, tenant_id, step, exc, attempt, duration_ms)
            duration_ms = (time.monotonic() - started) * 1000
            findings[step] = finding

            with SessionLocal.begin() as session:
                checkpoint = session.execute(
                    select(CheckpointRecord).where(
                        CheckpointRecord.workflow_id == workflow_id,
                        CheckpointRecord.step_name == step,
                    )
                ).scalar_one()
                if checkpoint.fencing_token != fencing_token:
                    append_audit(session, workflow_id, tenant_id, "system",
                                 "step.fencing_rejected", {"step": step})
                    return {"workflow_id": workflow_id, "status": "processing",
                            "claimed": False, "step_in_progress": step}
                checkpoint.status = "completed"
                checkpoint.output_payload = finding.model_dump(mode="json")
                checkpoint.error_type = None
                checkpoint.lease_owner = None
                checkpoint.lease_expires_at = None
                checkpoint.completed_at = _now()
                checkpoint.updated_at = _now()
                record = session.get(WorkflowRecord, workflow_id)
                record.updated_at = _now()
                append_audit(session, workflow_id, tenant_id, "system",
                             "step.completed",
                             {"step": step, "status": finding.status,
                              "duration_ms": round(duration_ms, 1)})
                record_span(session, workflow_id=workflow_id, tenant_id=tenant_id,
                            span_name=f"step:{step}", duration_ms=duration_ms,
                            attributes={"status": finding.status, "attempt": attempt})
            metrics.inc("workflow_steps_total", {"step": step, "status": "completed"})
            metrics.observe_seconds("workflow_step_duration_seconds",
                                    duration_ms / 1000, {"step": step})

        decision = findings["decision"]
        status = WorkflowStatus(decision.status)
        ordered = [findings[step] for step in STEPS]
        result = LoanResult(
            workflow_id=workflow_id,
            application_id=application.application_id,
            status=status,
            debt_to_income_ratio=findings["risk"].data["dti"],
            findings=ordered,
            recommendation=decision.summary,
            approval_required=True,
            copilot={
                "brief": findings["brief"].data["brief"],
                "brief_version": findings["brief"].data["brief_version"],
                "checklist": findings["brief"].data["checklist"],
                "evidence": findings["brief"].data["evidence"],
                "generation": findings["brief"].data["generation"],
                "rejected_claims": findings["brief"].data["rejected_claims"],
                "approval": None,
                "edits": [],
            },
        )
        with SessionLocal.begin() as session:
            record = session.get(WorkflowRecord, workflow_id)
            validate_transition("workflow", record.status, status.value)
            record.status = status.value
            record.result_payload = result.model_dump(mode="json")
            record.failed_step = None
            record.last_error_type = None
            record.updated_at = _now()
            append_audit(session, workflow_id, tenant_id, "system",
                         "workflow.analysis_completed",
                         {"status": status.value,
                          "dti": findings["risk"].data["dti"],
                          "attempt": attempt})
            escalation = evaluate_escalation(
                [finding.model_dump(mode="json") for finding in ordered],
                status.value)
            if escalation:
                create_task(session, workflow_id=workflow_id, tenant_id=tenant_id,
                            **escalation)
        metrics.inc("workflows_completed_total", {"status": status.value})
        log_event("workflow.completed", workflow_id=workflow_id,
                  tenant_id=tenant_id, status=status.value, attempt=attempt)
        return {"workflow_id": workflow_id, "status": status.value, "claimed": True}

    def _fail_workflow(self, workflow_id, tenant_id, step, exc, attempt,
                       duration_ms) -> dict:
        dead = attempt >= self.settings.workflow_max_attempts
        status = (WorkflowStatus.DEAD_LETTER if dead else WorkflowStatus.FAILED).value
        with SessionLocal.begin() as session:
            checkpoint = session.execute(
                select(CheckpointRecord).where(
                    CheckpointRecord.workflow_id == workflow_id,
                    CheckpointRecord.step_name == step,
                )
            ).scalar_one()
            checkpoint.status = "failed"
            checkpoint.error_type = type(exc).__name__
            checkpoint.lease_owner = None
            checkpoint.lease_expires_at = None
            checkpoint.updated_at = _now()
            record = session.get(WorkflowRecord, workflow_id)
            record.status = status
            record.failed_step = step
            record.last_error_type = type(exc).__name__
            record.updated_at = _now()
            append_audit(session, workflow_id, tenant_id, "system",
                         "workflow.dead_lettered" if dead else "workflow.failed",
                         {"step": step, "error_type": type(exc).__name__,
                          "attempt": attempt,
                          "completed_steps": STEPS[:STEPS.index(step)]})
            record_span(session, workflow_id=workflow_id, tenant_id=tenant_id,
                        span_name=f"step:{step}", status="error",
                        duration_ms=duration_ms,
                        attributes={"error_type": type(exc).__name__})
            escalation = evaluate_escalation([], status)
            if escalation:
                create_task(session, workflow_id=workflow_id, tenant_id=tenant_id,
                            **escalation)
        metrics.inc("workflows_failed_total", {"step": step, "status": status})
        log_event("workflow.failed", workflow_id=workflow_id, tenant_id=tenant_id,
                  step=step, error_type=type(exc).__name__, status=status)
        return {"workflow_id": workflow_id, "status": status,
                "failed_step": step, "error_type": type(exc).__name__,
                "claimed": True}

    # -- recovery ---------------------------------------------------------
    def recover(self, workflow_id: str, tenant_id: str, actor_id: str,
                request: RecoverRequest, idempotency_key: str | None = None):
        body = request.model_dump(mode="json")
        digest = canonical_hash(body)
        key = idempotency_key or f"auto-{uuid.uuid4()}"
        with SessionLocal.begin() as session:
            record = session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()
            if not record:
                return None, {}, False
            if idempotency_key:
                existing = session.execute(
                    select(RecoveryAttemptRecord).where(
                        RecoveryAttemptRecord.tenant_id == tenant_id,
                        RecoveryAttemptRecord.workflow_id == workflow_id,
                        RecoveryAttemptRecord.idempotency_key == key,
                    )
                ).scalar_one_or_none()
                if existing:
                    if existing.request_hash != digest:
                        raise IdempotencyConflict(
                            "Recovery idempotency key reused with a different body.")
                    return record, {"recovery_id": existing.id,
                                    "from_step": existing.from_step,
                                    "replayed": True}, False
            status = record.status
            if status == WorkflowStatus.QUEUED.value:
                raise RecoveryNotAllowed("Workflow is already queued.")
            if status in (WorkflowStatus.APPROVED.value,
                          WorkflowStatus.REJECTED.value,
                          WorkflowStatus.PENDING_HUMAN_REVIEW.value):
                raise RecoveryNotAllowed(
                    f"Workflow in state {status} cannot be recovered; "
                    "use the human review decision instead.")
            if status == WorkflowStatus.DEAD_LETTER.value and not request.force:
                raise RecoveryNotAllowed(
                    "Workflow is dead-lettered; recovery requires force=true "
                    "after fixing the root cause.")
            if status == WorkflowStatus.PROCESSING.value and not request.force:
                updated = _aware(record.updated_at)
                stale = updated and (_now() - updated).total_seconds() \
                    >= self.settings.stale_processing_seconds
                if not stale:
                    raise RecoveryNotAllowed(
                        "Workflow is actively processing; wait for the lease "
                        "to expire or use force=true.")
            checkpoints = session.execute(
                select(CheckpointRecord).where(
                    CheckpointRecord.workflow_id == workflow_id)
                .order_by(CheckpointRecord.step_index)
            ).scalars().all()
            if request.from_step:
                from_index = STEPS.index(request.from_step)
                for checkpoint in checkpoints:
                    if checkpoint.step_index >= from_index:
                        checkpoint.status = "pending"
                        checkpoint.output_payload = None
                        checkpoint.error_type = None
                        checkpoint.lease_owner = None
                        checkpoint.lease_expires_at = None
                        checkpoint.completed_at = None
                        checkpoint.updated_at = _now()
                from_step = request.from_step
            else:
                from_step = next(
                    (c.step_name for c in checkpoints if c.status != "completed"),
                    None)
                for checkpoint in checkpoints:
                    if checkpoint.status in {"failed", "running"}:
                        checkpoint.status = "pending"
                        checkpoint.lease_owner = None
                        checkpoint.lease_expires_at = None
                        checkpoint.updated_at = _now()
            validate_transition("workflow", status, "queued")
            record.status = WorkflowStatus.QUEUED.value
            record.recovery_count = (record.recovery_count or 0) + 1
            if status == WorkflowStatus.DEAD_LETTER.value:
                record.attempt_count = 0
            record.updated_at = _now()
            attempt_record = RecoveryAttemptRecord(
                id=str(uuid.uuid4()), workflow_id=workflow_id,
                tenant_id=tenant_id, idempotency_key=key, request_hash=digest,
                actor_id=actor_id, from_step=from_step, forced=request.force,
            )
            session.add(attempt_record)
            session.add(OutboxRecord(
                id=str(uuid.uuid4()), workflow_id=workflow_id,
                event_type="loan.workflow.recovery_requested",
                payload={"workflow_id": workflow_id, "from_step": from_step},
                status="pending",
            ))
            append_audit(session, workflow_id, tenant_id, actor_id,
                         "workflow.recovery_requested",
                         {"from_step": from_step, "force": request.force,
                          "reason": request.reason,
                          "previous_status": status,
                          "recovery_count": record.recovery_count})
            info = {"recovery_id": attempt_record.id, "from_step": from_step,
                    "replayed": False}
        metrics.inc("workflow_recoveries_total", {"from_step": from_step or "none"})
        return record, info, True

    def recover_stale(self, tenant_id: str | None = None,
                      actor_id: str = "system", limit: int = 50) -> list[dict]:
        cutoff = _now() - timedelta(seconds=self.settings.stale_processing_seconds)
        with SessionLocal() as session:
            query = select(WorkflowRecord).where(
                WorkflowRecord.status == WorkflowStatus.PROCESSING.value,
                WorkflowRecord.updated_at < cutoff,
            )
            if tenant_id:
                query = query.where(WorkflowRecord.tenant_id == tenant_id)
            stale = session.execute(query.limit(limit)).scalars().all()
            targets = [(record.id, record.tenant_id) for record in stale]
        recovered = []
        for workflow_id, owner_tenant in targets:
            try:
                _record, info, created = self.recover(
                    workflow_id, owner_tenant, actor_id,
                    RecoverRequest(reason="stale processing reclaim"))
                if created:
                    recovered.append({"workflow_id": workflow_id,
                                      "tenant_id": owner_tenant, **info})
            except (RecoveryNotAllowed, IdempotencyConflict):
                continue
        return recovered

    # -- reads / human review ---------------------------------------------
    def get(self, workflow_id: str, tenant_id: str):
        with SessionLocal() as session:
            return session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()

    def checkpoints(self, workflow_id: str, tenant_id: str) -> list[dict]:
        with SessionLocal() as session:
            rows = session.execute(
                select(CheckpointRecord).where(
                    CheckpointRecord.workflow_id == workflow_id,
                    CheckpointRecord.tenant_id == tenant_id,
                ).order_by(CheckpointRecord.step_index)
            ).scalars().all()
            return [{
                "step": row.step_name, "step_index": row.step_index,
                "status": row.status, "attempt_count": row.attempt_count,
                "error_type": row.error_type,
                "step_idempotency_key": row.step_idempotency_key,
                "lease_owner": row.lease_owner,
                "fencing_token": row.fencing_token,
                "completed_at": row.completed_at.isoformat()
                if row.completed_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            } for row in rows]

    def review(self, workflow_id: str, tenant_id: str, actor_id: str,
               decision: str, reason: str):
        if decision not in {"approve", "reject", "request_information"}:
            raise ValueError("Unsupported review decision")
        with SessionLocal.begin() as session:
            record = session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()
            if not record:
                return None
            if record.status not in {
                WorkflowStatus.PENDING_HUMAN_REVIEW.value,
                WorkflowStatus.NEEDS_INFORMATION.value,
            }:
                raise ValueError("Workflow is not awaiting human review")
            if record.status == WorkflowStatus.NEEDS_INFORMATION.value \
                    and decision != "request_information":
                raise ValueError(
                    "Workflow needs information; recover/resubmit before deciding.")
            new_status = {
                "approve": WorkflowStatus.APPROVED,
                "reject": WorkflowStatus.REJECTED,
                "request_information": WorkflowStatus.NEEDS_INFORMATION,
            }[decision]
            validate_transition("workflow", record.status, new_status.value)
            record.status = new_status.value
            record.updated_at = _now()
            if record.result_payload:
                payload = dict(record.result_payload)
                payload["status"] = new_status.value
                payload["recommendation"] = f"Human reviewer: {decision}. {reason}"
                record.result_payload = payload
            append_audit(session, workflow_id, tenant_id, actor_id,
                         "human_review.submitted",
                         {"decision": decision, "reason": reason})
            for task in session.execute(
                select(HumanTaskRecord).where(
                    HumanTaskRecord.workflow_id == workflow_id,
                    HumanTaskRecord.tenant_id == tenant_id,
                    HumanTaskRecord.status.in_(["open", "claimed"]),
                )
            ).scalars():
                task.status = "resolved"
                task.resolution = decision
                task.resolution_reason = reason
                task.assignee_id = task.assignee_id or actor_id
                task.resolved_at = _now()
                task.updated_at = _now()
            return record


    # -- Loan Review Copilot brief approval ------------------------------
    def _copilot_record(self, session, workflow_id, tenant_id):
        record = session.execute(
            select(WorkflowRecord).where(
                WorkflowRecord.id == workflow_id,
                WorkflowRecord.tenant_id == tenant_id,
            )
        ).scalar_one_or_none()
        if record is None:
            return None, None
        copilot = (record.result_payload or {}).get("copilot")
        return record, copilot

    def get_copilot(self, workflow_id: str, tenant_id: str):
        """Brief + checklist + evidence + approval, tenant-scoped."""
        with SessionLocal() as session:
            record, copilot = self._copilot_record(
                session, workflow_id, tenant_id)
            if record is None:
                return None
            return {"workflow_id": record.id,
                    "application_id": record.application_id,
                    "status": record.status, "copilot": copilot}

    def decide_brief(self, workflow_id, tenant_id, actor_id, decision,
                     brief_version_value, reason):
        """Approve/reject the exact brief version shown to the reviewer.

        This approves the brief and its recommended next step; it does
        not approve the loan (the existing human review decision does).
        A stale version is a conflict, never a silent approval.
        """
        if decision not in {"approve", "reject"}:
            raise ValueError("Unsupported brief decision")
        with SessionLocal.begin() as session:
            record, copilot = self._copilot_record(
                session, workflow_id, tenant_id)
            if record is None:
                return None
            if not copilot:
                raise ValueError("No review brief exists for this workflow yet")
            if brief_version_value != copilot["brief_version"]:
                raise ValueError(
                    "Brief version mismatch: the brief changed since it "
                    "was shown; reload before deciding.")
            approval = {
                "decision": decision,
                "brief_version": copilot["brief_version"],
                "actor_id": actor_id, "reason": reason,
                "decided_at": _now().isoformat(),
            }
            payload = dict(record.result_payload)
            payload["copilot"] = {**copilot, "approval": approval}
            record.result_payload = payload
            record.updated_at = _now()
            append_audit(session, workflow_id, tenant_id, actor_id,
                         f"brief.{decision}d" if decision == "approve"
                         else "brief.rejected",
                         {"brief_version": copilot["brief_version"],
                          "recommended_next_step":
                              copilot["brief"]["recommended_next_step"],
                          "reason": reason})
            return {"workflow_id": workflow_id, "approval": approval}

    def edit_brief(self, workflow_id, tenant_id, actor_id,
                   expected_version, claims, risks, recommended_next_step):
        """Edit the brief: citations re-validated, new version minted,
        any prior approval invalidated (approval binds to a version)."""
        with SessionLocal.begin() as session:
            record, copilot = self._copilot_record(
                session, workflow_id, tenant_id)
            if record is None:
                return None
            if not copilot:
                raise ValueError("No review brief exists for this workflow yet")
            if expected_version != copilot["brief_version"]:
                raise ValueError(
                    "Brief version mismatch: reload before editing.")
            valid_ids = {e["citation_id"] for e in copilot["evidence"]}
            kept, rejected = validate_claims(claims, valid_ids)
            if rejected or not kept:
                raise ValueError(
                    "Edited brief contains a claim without a valid "
                    "citation; uncited claims do not render.")
            checklist = [ChecklistItem.model_validate(item)
                         for item in copilot["checklist"]]
            brief = ReviewBrief(
                claims=kept, risks=risks,
                recommended_next_step=recommended_next_step)
            brief = brief.model_copy(
                update={"version": brief_version(brief, checklist)})
            previous_approval = copilot.get("approval")
            edits = list(copilot.get("edits", [])) + [{
                "actor_id": actor_id,
                "from_version": copilot["brief_version"],
                "to_version": brief.version,
                "invalidated_approval": bool(previous_approval),
                "edited_at": _now().isoformat(),
            }]
            payload = dict(record.result_payload)
            payload["copilot"] = {
                **copilot, "brief": brief.model_dump(mode="json"),
                "brief_version": brief.version,
                "approval": None,  # edit invalidates prior approval
                "edits": edits,
            }
            record.result_payload = payload
            record.updated_at = _now()
            append_audit(session, workflow_id, tenant_id, actor_id,
                         "brief.edited",
                         {"from_version": copilot["brief_version"],
                          "to_version": brief.version,
                          "invalidated_approval": bool(previous_approval)})
            return {"workflow_id": workflow_id,
                    "brief_version": brief.version,
                    "approval": None,
                    "invalidated_approval": bool(previous_approval)}

    def audit(self, workflow_id: str, tenant_id: str):
        with SessionLocal() as session:
            return session.execute(
                select(AuditRecord).where(
                    AuditRecord.workflow_id == workflow_id,
                    AuditRecord.tenant_id == tenant_id,
                ).order_by(AuditRecord.seq, AuditRecord.created_at)
            ).scalars().all()

    def audit_verify(self, workflow_id: str, tenant_id: str) -> dict:
        with SessionLocal() as session:
            return verify_chain(session, workflow_id, tenant_id)
