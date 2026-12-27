from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkflowStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    PENDING_HUMAN_REVIEW = "pending_human_review"
    NEEDS_INFORMATION = "needs_information"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


class LoanApplication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str = Field(min_length=1, max_length=100)
    applicant_name: str = Field(min_length=1, max_length=200)
    monthly_income: float = Field(gt=0)
    monthly_obligations: float = Field(ge=0)
    requested_loan_amount: float = Field(gt=0)
    documents: list[str] = Field(default_factory=list)
    document_text: str = Field(default="", max_length=20000)
    # Optional extracted values (demo extraction contract). When absent,
    # labelled patterns in document_text are used, e.g.
    # "documented income: 5200; name on document: Taylor Example".
    documented_monthly_income: float | None = Field(default=None, gt=0)
    document_applicant_name: str | None = Field(default=None, max_length=200)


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


class ChecklistItem(BaseModel):
    """One policy-as-code rule outcome. Set by pure functions only."""

    model_config = ConfigDict(extra="forbid")
    rule: str
    status: str = Field(pattern="^(pass|flag|missing)$")
    detail: str
    observed: Any = None
    expected: Any = None


class BriefClaim(BaseModel):
    """One brief claim. A claim without citation ids is invalid schema,
    and a claim citing unknown evidence is rejected before rendering."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=1000)
    citation_ids: list[str] = Field(min_length=1, max_length=10)


class ReviewBrief(BaseModel):
    """The underwriter brief. The model (or offline extractive builder)
    writes claims/risks; code validates citations and derives the
    recommended next step from the checklist, never from document text.
    `version` is a content hash: approval binds to this exact version,
    and any edit produces a new version and invalidates approval."""

    model_config = ConfigDict(extra="forbid")
    claims: list[BriefClaim] = Field(min_length=1, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)
    recommended_next_step: str = Field(
        pattern="^(human_review|verify_flagged_items|request_information)$")
    version: str = ""


class BriefDecisionRequest(BaseModel):
    """Approve/reject the exact brief version the reviewer is looking at."""

    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|reject)$")
    brief_version: str = Field(min_length=1, max_length=100)
    reason: str = Field(default="reviewed in dashboard",
                        min_length=3, max_length=2000)


class BriefEditRequest(BaseModel):
    """Edit brief content. Citations are re-validated against the same
    evidence catalog; editing invalidates any prior approval."""

    model_config = ConfigDict(extra="forbid")
    brief_version: str = Field(min_length=1, max_length=100)
    claims: list[BriefClaim] = Field(min_length=1, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)
    recommended_next_step: str = Field(
        pattern="^(human_review|verify_flagged_items|request_information)$")


class LoanResult(BaseModel):
    workflow_id: str
    application_id: str
    status: WorkflowStatus
    debt_to_income_ratio: float | None = None
    findings: list[AgentFinding] = Field(default_factory=list)
    recommendation: str
    approval_required: bool = True
    # Loan Review Copilot surface: brief, checklist, evidence, approval.
    copilot: dict[str, Any] | None = None


class ReviewDecision(BaseModel):
    decision: str = Field(pattern="^(approve|reject|request_information)$")
    reason: str = Field(min_length=3, max_length=2000)


class RecoverRequest(BaseModel):
    """Resume a failed/stale workflow from its last completed checkpoint.

    `from_step` optionally discards checkpoints from that step onward
    (e.g. after fixing a bad policy document, re-run "policy" and
    everything downstream). `force` is required to recover a
    dead-lettered workflow or one still marked processing.
    """

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="operator recovery", min_length=3, max_length=2000)
    from_step: str | None = Field(
        default=None,
        pattern="^(document|policy|risk|compliance|brief|decision)$",
    )
    force: bool = False
