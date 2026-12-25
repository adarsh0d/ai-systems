from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Workflow(str, Enum):
    invoice = "invoice"
    reconciliation = "reconciliation"
    support_order = "support_order"
    loan_verification = "loan_verification"


class CaseStatus(str, Enum):
    open = "open"
    in_progress = "in_progress"
    resolved = "resolved"
    closed = "closed"


class Priority(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class CaseCreate(BaseModel):
    # extra="forbid" is a security control: a client-supplied tenant_id is
    # rejected with 422. Tenant identity comes from the session token only.
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=300)
    workflow: Workflow
    priority: Priority = Priority.medium
    description: str = Field(default="", max_length=5000)


class CaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=3, max_length=300)
    status: CaseStatus | None = None
    priority: Priority | None = None
    description: str | None = Field(default=None, max_length=5000)


class CaseOut(BaseModel):
    id: str
    tenant_id: str
    title: str
    workflow: str
    status: str
    priority: str
    description: str
    created_by: str
    created_at: datetime
    updated_at: datetime


class AuditOut(BaseModel):
    id: str
    tenant_id: str
    actor_id: str
    action: str
    resource_type: str
    resource_id: str
    request_id: str
    detail: str
    created_at: datetime


class LlmChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=8000)


class LoanApplicationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applicant_name: str = Field(min_length=2, max_length=200)
    declared_monthly_income: float = Field(gt=0)
    loan_amount: float = Field(default=0, ge=0)


class LoanDocumentIngest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_type: str = Field(pattern="^(payslip|id|bank_statement)$")
    filename: str = Field(min_length=1, max_length=300)
    content_text: str = Field(min_length=1, max_length=50000)


class LoanReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|request_documents|reject)$")
    note: str = Field(default="", max_length=1000)
