from enum import Enum
from typing import Any
from pydantic import BaseModel, Field, ConfigDict


class WorkflowStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    PENDING_HUMAN_REVIEW = "pending_human_review"
    NEEDS_INFORMATION = "needs_information"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class LoanApplication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str = Field(min_length=1, max_length=100)
    applicant_name: str = Field(min_length=1, max_length=200)
    monthly_income: float = Field(gt=0)
    monthly_obligations: float = Field(ge=0)
    requested_loan_amount: float = Field(gt=0)
    documents: list[str] = Field(default_factory=list)
    document_text: str = Field(default="", max_length=20000)


class Evidence(BaseModel):
    source: str
    text: str
    score: float = 0.0
    chunk_id: str


class AgentFinding(BaseModel):
    agent: str
    status: str
    summary: str
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


class LoanResult(BaseModel):
    workflow_id: str
    application_id: str
    status: WorkflowStatus
    debt_to_income_ratio: float | None = None
    findings: list[AgentFinding] = Field(default_factory=list)
    recommendation: str
    approval_required: bool = True


class ReviewDecision(BaseModel):
    decision: str = Field(pattern="^(approve|reject|request_information)$")
    reason: str = Field(min_length=3, max_length=2000)
