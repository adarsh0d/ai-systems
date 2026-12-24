"""Case ingestion: validated, idempotent customer/order case creation.

Idempotency contract (safe to retry / reprocess):
- Same `Idempotency-Key` header + same payload  -> existing case, created=false
- Same `Idempotency-Key` + different payload    -> 409 conflict
- Same `case_id` (even without a key)           -> existing case, created=false
- Re-ingesting never duplicates the case, its summary facts, or its turns.

A created case seeds the chat session's rolling summary with structured
facts (customer, order, product, amount, issue, resolution), so the agent
can recall them after the verbatim window overflows. In production this
store would be a database table with unique constraints on case_id and
idempotency_key; the semantics here mirror that.

Before a case is created the order is looked up in the order registry
(seeded demo orders below; production would query the orders service):
an unknown order, or an order belonging to a different customer, stops
ingestion. Identity comes from the logged-in customer: the
`X-Customer-Id` header takes precedence over the body claim (production
derives it from a verified session/token, never from the request body).
"""
import hashlib
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Resolution(str, Enum):
    replacement = "replacement"
    refund = "refund"
    exchange = "exchange"
    other = "other"


class CaseIngest(BaseModel):
    # Strict pydantic validation: unknown fields are rejected, not
    # silently ignored, so a frontend cannot smuggle extra claims in.
    model_config = ConfigDict(extra="forbid")
    case_id: str | None = Field(default=None, min_length=3, max_length=64,
                                pattern=r"^[A-Za-z0-9._-]+$")
    # Optional in the body when the logged-in identity arrives via the
    # X-Customer-Id header; the endpoint requires one of the two and the
    # header wins. Resolved identity is written back before hashing.
    customer_id: str | None = Field(default=None, min_length=3, max_length=64,
                                    pattern=r"^[A-Za-z0-9._-]+$")
    customer_name: str = Field(min_length=1, max_length=80)
    customer_email: str | None = None
    order_id: str = Field(pattern=r"^[A-Z]?-?\d{3,}$")
    # Client-reported SKU is a claim only: the backend replaces it with
    # the verified order record's SKU before it can enter an approval
    # payload hash (see app/approvals.py).
    sku: str | None = Field(default=None, max_length=64,
                            pattern=r"^[A-Za-z0-9._-]+$")
    product: str = Field(min_length=2, max_length=120)
    amount_paid: float = Field(ge=0, le=100_000)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    issue: str = Field(min_length=3, max_length=500)
    requested_resolution: Resolution | None = None
    session_id: str | None = Field(default=None, max_length=128)

    @field_validator("customer_email")
    @classmethod
    def _email_shape(cls, v: str | None) -> str | None:
        if v is not None and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v):
            raise ValueError("customer_email is not a valid email address")
        return v

    @field_validator("customer_name", "product", "issue")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    def payload_hash(self) -> str:
        """Hash of the case-defining fields (session binding excluded, so a
        retry from a new session is still the same ingestion)."""
        data = self.model_dump(mode="json", exclude={"session_id"})
        return hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()).hexdigest()

    def summary_facts(self) -> list[str]:
        first = self.customer_name.split()[0]
        facts = [f"customer is {first}", f"order is #{self.order_id}",
                 f"ordered {self.product.lower()}",
                 f"paid ${self.amount_paid:g}",
                 f"issue is {self.issue.rstrip('.').lower()}"]
        if self.requested_resolution and \
                self.requested_resolution != Resolution.other:
            facts.append(f"wants a {self.requested_resolution.value}")
        return facts


@dataclass
class Case:
    case_id: str
    customer_id: str
    customer_name: str
    order_id: str
    product: str
    amount_paid: float
    currency: str
    issue: str
    requested_resolution: str | None
    session_id: str | None
    created_at: str
    sku: str | None = None  # verified order SKU, set by the backend
    order_verified: bool = False
    approval_status: str = "not_requested"  # pending|approved|rejected|...
    approval_id: str | None = None
    saved_request_id: str | None = None
    # Optimistic-locking version, mirrored in the DB case record;
    # every canonical change (choice, approval, execution) bumps it.
    version: int = 1
    execution_status: str = "not_started"  # queued|executing|completed|dead_letter
    # Appended-message bookkeeping, updated in the same transaction as
    # the message append + outbox event (app/db.py).
    message_count: int = 0
    last_message_at: str | None = None
    # Email is stored for the case record but never echoed in API responses,
    # summaries, or traces.
    customer_email: str | None = field(default=None, repr=False)

    def public(self, created: bool) -> dict:
        return {
            "case_id": self.case_id, "created": created,
            "customer_id": self.customer_id,
            "customer_name": self.customer_name,
            "order_id": self.order_id, "product": self.product,
            "amount_paid": self.amount_paid, "currency": self.currency,
            "issue": self.issue,
            "requested_resolution": self.requested_resolution,
            "session_id": self.session_id, "created_at": self.created_at,
            "order_verified": self.order_verified,
            "approval_status": self.approval_status,
            "approval_id": self.approval_id,
            "saved_request_id": self.saved_request_id,
            "version": self.version,
            "execution_status": self.execution_status,
            "sku": self.sku,
            "message_count": self.message_count,
            "last_message_at": self.last_message_at,
        }


class IdempotencyConflict(Exception):
    pass


class CaseStore:
    def __init__(self) -> None:
        self._cases: dict[str, Case] = {}
        self._keys: dict[str, tuple[str, str]] = {}  # key -> (hash, case_id)
        self._lock = threading.Lock()

    def ingest(self, payload: CaseIngest,
               idempotency_key: str | None) -> tuple[Case, bool]:
        """Create or return the existing case. Returns (case, created)."""
        digest = payload.payload_hash()
        with self._lock:
            if idempotency_key:
                seen = self._keys.get(idempotency_key)
                if seen:
                    seen_hash, seen_case_id = seen
                    if seen_hash != digest:
                        raise IdempotencyConflict(
                            "Idempotency-Key was already used with a "
                            "different payload")
                    return self._cases[seen_case_id], False
            if payload.case_id and payload.case_id in self._cases:
                existing = self._cases[payload.case_id]
                if idempotency_key:
                    self._keys[idempotency_key] = (digest, existing.case_id)
                return existing, False
            case = Case(
                case_id=payload.case_id or f"case-{uuid.uuid4().hex[:12]}",
                customer_id=payload.customer_id,
                customer_name=payload.customer_name,
                customer_email=payload.customer_email,
                order_id=payload.order_id, sku=payload.sku,
                product=payload.product,
                amount_paid=payload.amount_paid, currency=payload.currency,
                issue=payload.issue,
                requested_resolution=(payload.requested_resolution.value
                                      if payload.requested_resolution else None),
                session_id=payload.session_id,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            self._cases[case.case_id] = case
            if idempotency_key:
                self._keys[idempotency_key] = (digest, case.case_id)
            return case, True

    def get(self, case_id: str) -> Case | None:
        return self._cases.get(case_id)

    def list(self) -> list[Case]:
        return list(self._cases.values())

    def order_owners(self) -> dict[str, str]:
        """order_id -> customer_id, for ownership guardrails."""
        return {c.order_id: c.customer_id for c in self._cases.values()}

    def case_for_session(self, session_id: str) -> Case | None:
        for case in self._cases.values():
            if case.session_id == session_id:
                return case
        return None

    def reset(self) -> None:
        with self._lock:
            self._cases.clear()
            self._keys.clear()


# ------------------------------------------------------------ order registry
@dataclass
class OrderRecord:
    order_id: str
    customer_id: str
    product: str
    amount_paid: float
    currency: str = "USD"
    status: str = "delivered"
    # Verified SKU from the order registry; bound into the human
    # approval payload hash so an approval cannot be replayed against
    # a different item.
    sku: str = ""

    def public(self) -> dict:
        return {"order_id": self.order_id, "customer_id": self.customer_id,
                "product": self.product, "amount_paid": self.amount_paid,
                "currency": self.currency, "status": self.status,
                "sku": self.sku}


# Seeded demo orders (the live-demo order is 1042). Production replaces
# this dict with a call to the orders service / database; the lookup and
# ownership semantics stay the same.
DEMO_ORDERS: dict[str, OrderRecord] = {o.order_id: o for o in [
    OrderRecord("1042", "cust-adarsh", "Wireless headphones", 129, sku="SKU-HP-1042"),
    OrderRecord("2210", "cust-priya", "Laptop stand", 59, sku="SKU-LS-2210"),
    OrderRecord("3095", "cust-elena", "Desk monitor", 349, sku="SKU-DM-3095"),
    OrderRecord("5560", "cust-kenji", "Mechanical keyboard", 89, sku="SKU-MK-5560"),
    OrderRecord("7781", "cust-marcus", "Running shoes", 140, sku="SKU-RS-7781"),
    OrderRecord("9012", "cust-sofia", "Coffee maker", 199, sku="SKU-CM-9012"),
]}


class OrderLookupError(Exception):
    """Order not found, or not owned by this customer. `status` is the
    HTTP status the API should return (404 unknown, 403 not theirs)."""

    def __init__(self, detail: str, status: int = 403):
        super().__init__(detail)
        self.status = status


def lookup_order(order_id: str, customer_id: str | None,
                 registry: dict[str, OrderRecord] | None = None) -> OrderRecord:
    """Look an order up and prove it belongs to the logged-in customer.

    Customer isolation lives here: a mismatch (unknown order, or another
    customer's order, or no identity) raises and stops the caller --
    ingestion and the get_order tool both go through this check.
    """
    registry = DEMO_ORDERS if registry is None else registry
    order = registry.get(str(order_id))
    if order is None:
        raise OrderLookupError(f"order #{order_id} was not found", status=404)
    if not customer_id or order.customer_id != customer_id:
        raise OrderLookupError(
            f"order #{order_id} does not belong to this customer", status=403)
    return order
