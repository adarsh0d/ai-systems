import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.domain.models import LoanApplication, LoanResult, WorkflowStatus, AgentFinding
from app.infrastructure.database import SessionLocal, WorkflowRecord, AuditRecord, OutboxRecord
from app.agents.document_agent import DocumentAgent
from app.agents.policy_agent import PolicyAgent
from app.agents.risk_agent import RiskAgent
from app.agents.compliance_agent import ComplianceAgent
from app.agents.decision_agent import DecisionAgent
from app.rag.service import LoanRagService


class IdempotencyConflict(Exception):
    pass


class WorkflowService:
    def __init__(self):
        self.rag = LoanRagService()
        self.documents = DocumentAgent()
        self.policy = PolicyAgent(self.rag)
        self.risk = RiskAgent()
        self.compliance = ComplianceAgent()
        self.decision = DecisionAgent()

    @staticmethod
    def _audit(session, workflow_id, tenant_id, actor_id, action, details):
        session.add(AuditRecord(
            id=str(uuid.uuid4()), workflow_id=workflow_id,
            tenant_id=tenant_id, actor_id=actor_id,
            action=action, details=details,
        ))

    def submit(self, application: LoanApplication, tenant_id: str, actor_id: str, key: str):
        payload = application.model_dump(mode="json")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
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
                        raise IdempotencyConflict("Idempotency key reused with a different payload.")
                    return existing, False

                record = WorkflowRecord(
                    id=workflow_id, tenant_id=tenant_id,
                    idempotency_key=key, request_hash=digest,
                    application_id=application.application_id,
                    status=WorkflowStatus.QUEUED.value,
                    request_payload=payload,
                )
                session.add(record)
                session.add(OutboxRecord(
                    id=str(uuid.uuid4()), workflow_id=workflow_id,
                    event_type="loan.workflow.submitted",
                    payload={"workflow_id": workflow_id},
                    status="pending",
                ))
                self._audit(session, workflow_id, tenant_id, actor_id,
                            "workflow.submitted", {"application_id": application.application_id})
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
                    raise IdempotencyConflict("Idempotency key reused with a different payload.")
                return existing, False

    def process(self, workflow_id: str, tenant_id: str):
        with SessionLocal.begin() as session:
            record = session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()
            if not record or record.status not in (WorkflowStatus.QUEUED.value, WorkflowStatus.PROCESSING.value):
                return
            record.status = WorkflowStatus.PROCESSING.value
            payload = dict(record.request_payload)

        application = LoanApplication.model_validate(payload)
        try:
            doc = self.documents.run(application)
            # These analyses are independent. Parallelize only when adapters are thread-safe.
            policy = self.policy.run(application, tenant_id=tenant_id)
            risk = self.risk.run(application)
            compliance = self.compliance.run(application, doc)
            decision = self.decision.run([doc, policy, risk, compliance])
            status = WorkflowStatus(decision.status)
            dti = risk.data["dti"]
            findings = [doc, policy, risk, compliance, decision]
            result = LoanResult(
                workflow_id=workflow_id,
                application_id=application.application_id,
                status=status,
                debt_to_income_ratio=dti,
                findings=findings,
                recommendation=decision.summary,
                approval_required=True,
            )
            with SessionLocal.begin() as session:
                record = session.get(WorkflowRecord, workflow_id)
                record.status = status.value
                record.result_payload = result.model_dump(mode="json")
                record.updated_at = datetime.now(timezone.utc)
                self._audit(session, workflow_id, tenant_id, "system",
                            "workflow.analysis_completed", {"status": status.value, "dti": dti})
        except Exception as exc:
            with SessionLocal.begin() as session:
                record = session.get(WorkflowRecord, workflow_id)
                if record:
                    record.status = WorkflowStatus.FAILED.value
                    record.updated_at = datetime.now(timezone.utc)
                self._audit(session, workflow_id, tenant_id, "system",
                            "workflow.failed", {"error_type": type(exc).__name__})
            raise

    def get(self, workflow_id: str, tenant_id: str):
        with SessionLocal() as session:
            return session.execute(
                select(WorkflowRecord).where(
                    WorkflowRecord.id == workflow_id,
                    WorkflowRecord.tenant_id == tenant_id,
                )
            ).scalar_one_or_none()

    def review(self, workflow_id: str, tenant_id: str, actor_id: str, decision: str, reason: str):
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
            if record.status != WorkflowStatus.PENDING_HUMAN_REVIEW.value:
                raise ValueError("Workflow is not awaiting human review")
            if decision == "approve":
                new_status = WorkflowStatus.APPROVED
            elif decision == "reject":
                new_status = WorkflowStatus.REJECTED
            else:
                new_status = WorkflowStatus.NEEDS_INFORMATION
            record.status = new_status.value
            record.updated_at = datetime.now(timezone.utc)
            if record.result_payload:
                record.result_payload["status"] = new_status.value
                record.result_payload["recommendation"] = f"Human reviewer: {decision}. {reason}"
            self._audit(session, workflow_id, tenant_id, actor_id,
                        "human_review.submitted", {"decision": decision, "reason": reason})
            return record

    def audit(self, workflow_id: str, tenant_id: str):
        with SessionLocal() as session:
            return session.execute(
                select(AuditRecord).where(
                    AuditRecord.workflow_id == workflow_id,
                    AuditRecord.tenant_id == tenant_id,
                ).order_by(AuditRecord.created_at)
            ).scalars().all()
