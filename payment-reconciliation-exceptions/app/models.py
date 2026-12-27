from __future__ import annotations
from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, field_validator

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

class LedgerEntry(Strict):
    entry_id: str
    reference: str
    counterparty: str
    amount_cents: int = Field(gt=0)
    currency: str = "USD"
    due_date: str
    account_ref: str = ""  # masked before evidence / model use

class Settlement(Strict):
    settlement_id: str
    reference: str
    counterparty: str
    amount_cents: int = Field(gt=0)
    currency: str = "USD"
    settled_date: str
    fee_cents: int = Field(default=0, ge=0)
    account_ref: str = ""
    note: str = ""  # untrusted: never treated as instruction

class IngestBatch(Strict):
    batch_id: str
    ledger: list[LedgerEntry] = []
    settlements: list[Settlement] = []

class ExceptionKind(str, Enum):
    amount_mismatch = "amount_mismatch"
    duplicate_settlement = "duplicate_settlement"
    missing_settlement = "missing_settlement"
    unexpected_settlement = "unexpected_settlement"
    currency_mismatch = "currency_mismatch"
    late_settlement = "late_settlement"

class Claim(Strict):
    text: str
    citation_ids: list[str] = Field(min_length=1)

class Explanation(Strict):
    exception_id: str
    claims: list[Claim] = Field(min_length=1)
    proposed_action: str
    confidence: float = Field(ge=0, le=1)

class ApproveRequest(Strict):
    exception_version: int
    decision: str = "approve"  # approve | reject
    @field_validator("decision")
    @classmethod
    def _d(cls, v: str) -> str:
        if v not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        return v
