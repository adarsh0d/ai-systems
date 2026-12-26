"""Concrete tools agents may call, registered on the safety gateway.

Tenant identity comes from ToolContext (authenticated), never from tool
payloads, so a prompt-injected payload cannot spoof another tenant:
payload models forbid extra fields, including tenant_id.
"""
from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.infrastructure.database import OutboxRecord, SessionLocal
from app.rag.service import LoanRagService, RagQueryIn
from app.runtime.tools import ToolContext, ToolGateway, ToolSpec


class DocumentCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: list[str] = Field(default_factory=list, max_length=50)
    document_text: str = Field(default="", max_length=20_000)


class DtiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_income: float = Field(gt=0)
    monthly_obligations: float = Field(ge=0)


class PolicySearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=2000)
    role: str = Field(default="reviewer", pattern="^(reviewer|administrator|applicant)$")


class NotifyReviewerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_id: str = Field(min_length=1, max_length=36)
    message: str = Field(min_length=3, max_length=1000)


def _document_check(payload: DocumentCheckIn, context: ToolContext) -> dict:
    names = " ".join(payload.documents).lower()
    text = payload.document_text.lower()
    has_identity = any(x in names or x in text
                       for x in ("identity", "passport", "driver license"))
    has_income = any(x in names or x in text
                     for x in ("income", "paystub", "salary", "bank statement"))
    missing = []
    if not has_identity:
        missing.append("identity evidence")
    if not has_income:
        missing.append("income evidence")
    return {"identity_present": has_identity, "income_present": has_income,
            "missing": missing}


def _dti(payload: DtiIn, context: ToolContext) -> dict:
    return {"dti": round(payload.monthly_obligations / payload.monthly_income, 4)}


def build_tool_gateway(rag: LoanRagService) -> ToolGateway:
    gateway = ToolGateway()

    def _policy_search(payload: PolicySearchIn, context: ToolContext) -> dict:
        return rag.query(
            RagQueryIn(question=payload.question),
            tenant_id=context.tenant_id,  # authenticated tenant, not payload
            role=payload.role,
        )

    def _notify_reviewer(payload: NotifyReviewerIn, context: ToolContext) -> dict:
        # Side-effecting example: writes a transactional outbox event.
        # The gateway requires human approval + idempotency key first.
        with SessionLocal.begin() as session:
            session.add(OutboxRecord(
                id=str(uuid.uuid4()), workflow_id=payload.workflow_id,
                event_type="human.notification.requested",
                payload={"message": payload.message, "tenant_id": context.tenant_id},
                status="pending",
            ))
        return {"queued": True, "workflow_id": payload.workflow_id}

    gateway.register(ToolSpec(
        name="document_indicator_check",
        description="Check identity/income document indicators (demo, not OCR).",
        input_model=DocumentCheckIn, handler=_document_check,
    ))
    gateway.register(ToolSpec(
        name="dti_calculator",
        description="Deterministic debt-to-income calculation.",
        input_model=DtiIn, handler=_dti,
    ))
    gateway.register(ToolSpec(
        name="policy_search",
        description="Hybrid policy RAG search with citations, tenant-scoped.",
        input_model=PolicySearchIn, handler=_policy_search, timeout_seconds=60.0,
    ))
    gateway.register(ToolSpec(
        name="notify_reviewer",
        description="Queue a reviewer notification via the outbox (write).",
        input_model=NotifyReviewerIn, handler=_notify_reviewer,
        side_effect="write", store_output=False,
    ))
    return gateway
