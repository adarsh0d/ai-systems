"""Human-in-the-loop approval before a replacement/refund is saved.

Asking for a replacement does not execute anything. It opens a pending
approval bound to the *hash of the exact payload* a person is asked to
approve -- not a boolean "approved" flag that later state can ride on:

    payload = {case_id, customer_id, order_id, sku, reason,
               request_id, action}
    payload_hash = sha256(canonical JSON of payload)

`sku` comes from the verified order record and `reason` is the case
issue at request time; `request_id` is minted per approval request, so
the hash cannot be replayed for a different order, item, reason or
request. The approver approves that hash (`approved_payload_hash` is
recorded at decision time). Before executing -- and again in the
worker immediately before the external side effect -- the backend
recomputes the hash from the live case + verified order and requires
all three to match: stored payload hash, approved hash, live hash.
A tampered approval record, a changed choice/reason, a swapped
order/SKU, or a tampered job payload therefore cannot sneak past:
execution is rejected and nothing is saved. Only then does the
durable workflow call the external replacement API, and only on its
success is the request saved (a record in `saved_requests`).
Rejection saves nothing. Approving twice is idempotent (same saved
request, no duplicate); deciding an already-decided approval the
other way is a conflict. Changing the customer's choice -- or the
reason/SKU behind a pending approval -- supersedes it, and a
superseded approval can never execute.

The approver identity comes from the staff member's verified session
token when one is sent (see app/auth.py); the body `approver` name is
the legacy demo fallback.
"""
import hashlib
import hmac
import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

APPROVABLE_ACTIONS = ("replacement", "refund")


class ApprovalConflict(Exception):
    pass


def approval_payload(*, case_id: str, customer_id: str, order_id: str,
                     sku: str, reason: str, request_id: str,
                     action: str) -> dict:
    """The exact payload a human approves. Every field that decides
    what executes is in here; anything outside it cannot change the
    outcome, and changing anything inside it changes the hash."""
    return {"case_id": case_id, "customer_id": customer_id,
            "order_id": str(order_id), "sku": sku or "",
            "reason": reason or "", "request_id": request_id,
            "action": action}


def payload_hash(payload: dict) -> str:
    """Full SHA-256 of the canonical (sorted-key) payload JSON."""
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def action_fingerprint(case_id: str, customer_id: str, order_id: str,
                       action: str, *, sku: str = "", reason: str = "",
                       request_id: str = "") -> str:
    """Hash of the exact action a human is asked to approve (the
    approval payload hash; kept under the historical name)."""
    return payload_hash(approval_payload(
        case_id=case_id, customer_id=customer_id, order_id=order_id,
        sku=sku, reason=reason, request_id=request_id, action=action))


@dataclass
class Approval:
    approval_id: str
    case_id: str
    customer_id: str
    order_id: str
    action: str                    # replacement | refund
    sku: str = ""                  # verified order SKU at request time
    reason: str = ""               # case issue at request time
    request_id: str = ""           # minted per approval request
    # Hash of the exact payload, frozen at request time. The fields
    # above are re-hashed and compared against it before execution,
    # so mutating any of them after the fact is detected.
    payload_hash: str = ""
    approved_payload_hash: str | None = None  # hash the human approved
    status: str = "pending"        # pending|approved|rejected|superseded
    created_at: str = ""
    decided_by: str | None = None
    decided_at: str | None = None
    saved_request_id: str | None = None
    version: int = 1               # optimistic-locking version
    workflow_id: str | None = None
    execution_status: str = "not_started"  # queued|executing|completed|dead_letter|rejected|superseded
    external_request_id: str | None = None

    def payload(self) -> dict:
        return approval_payload(
            case_id=self.case_id, customer_id=self.customer_id,
            order_id=self.order_id, sku=self.sku, reason=self.reason,
            request_id=self.request_id, action=self.action)

    @property
    def fingerprint(self) -> str:
        return self.payload_hash

    def verify_payload(self, *, live_case_id: str, live_customer_id: str,
                       live_order_id: str, live_sku: str,
                       live_reason: str, live_action: str) -> None:
        """Raise ApprovalConflict unless the stored payload, the hash
        the human approved, and the live case/order state all agree.

        This is the execution gate: a state change after approval
        (choice, reason, order, SKU) or a tampered approval/job
        record changes one of the hashes and execution is refused.
        """
        stored = payload_hash(self.payload())
        if not hmac.compare_digest(stored, self.payload_hash):
            raise ApprovalConflict(
                "approval payload was tampered with: stored fields no "
                "longer hash to the approved payload hash")
        if self.approved_payload_hash is not None and not \
                hmac.compare_digest(self.approved_payload_hash,
                                    self.payload_hash):
            raise ApprovalConflict(
                "approved payload hash does not match the approval "
                "payload; refusing to execute")
        live = payload_hash(approval_payload(
            case_id=live_case_id, customer_id=live_customer_id,
            order_id=live_order_id, sku=live_sku, reason=live_reason,
            request_id=self.request_id, action=live_action))
        if not hmac.compare_digest(live, self.payload_hash):
            raise ApprovalConflict(
                "case state changed since approval was requested "
                "(order/SKU/reason/action no longer match the approved "
                "payload hash); refusing to execute")

    def public(self) -> dict:
        return {
            "approval_id": self.approval_id, "case_id": self.case_id,
            "customer_id": self.customer_id, "order_id": self.order_id,
            "sku": self.sku, "reason": self.reason,
            "request_id": self.request_id,
            "action": self.action, "status": self.status,
            "created_at": self.created_at, "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "saved_request_id": self.saved_request_id,
            "request_saved": self.saved_request_id is not None,
            # The exact payload + its hash are what the human approves.
            "approval_payload": self.payload(),
            "payload_hash": self.payload_hash,
            "approved_payload_hash": self.approved_payload_hash,
            "action_fingerprint": self.fingerprint,
            "version": self.version,
            "workflow_id": self.workflow_id,
            "execution_status": self.execution_status,
            "external_request_id": self.external_request_id,
        }


class ApprovalStore:
    def __init__(self) -> None:
        self._approvals: dict[str, Approval] = {}
        # The saved replacement/refund requests: written ONLY on approval.
        self.saved_requests: list[dict] = []
        self._lock = threading.Lock()

    def request(self, *, case_id: str, customer_id: str, order_id: str,
                action: str, sku: str = "", reason: str = "") -> Approval:
        """Open (or reuse) the pending approval for this exact payload.

        A pending approval whose payload no longer matches (the
        customer changed their choice, or the reason/SKU changed) is
        superseded, never executed; the new payload gets a fresh
        request_id and therefore a fresh hash.
        """
        if action not in APPROVABLE_ACTIONS:
            raise ApprovalConflict(f"{action!r} does not need approval")
        with self._lock:
            for approval in self._approvals.values():
                if approval.case_id != case_id or approval.status != "pending":
                    continue
                if (approval.action == action
                        and approval.customer_id == customer_id
                        and approval.order_id == str(order_id)
                        and approval.sku == (sku or "")
                        and approval.reason == (reason or "")):
                    return approval
                approval.status = "superseded"
                approval.execution_status = "superseded"
                approval.version += 1
            request_id = f"appr-req-{uuid.uuid4().hex[:12]}"
            payload = approval_payload(
                case_id=case_id, customer_id=customer_id,
                order_id=order_id, sku=sku, reason=reason,
                request_id=request_id, action=action)
            approval = Approval(
                approval_id=f"appr-{uuid.uuid4().hex[:12]}",
                case_id=case_id, customer_id=customer_id,
                order_id=str(order_id), action=action, sku=sku or "",
                reason=reason or "", request_id=request_id,
                payload_hash=payload_hash(payload),
                created_at=datetime.now(timezone.utc).isoformat())
            self._approvals[approval.approval_id] = approval
            return approval

    def get(self, approval_id: str) -> Approval | None:
        return self._approvals.get(approval_id)

    def for_case(self, case_id: str) -> list[Approval]:
        return [a for a in self._approvals.values() if a.case_id == case_id]

    def pending(self) -> list[Approval]:
        return [a for a in self._approvals.values() if a.status == "pending"]

    def decide(self, approval_id: str, *, approve: bool,
               approver: str,
               expected_payload_hash: str | None = None) -> Approval:
        """A person approves or rejects the exact payload hash.

        Approval alone does NOT save/execute: the caller verifies the
        payload hash against the live case, runs the durable workflow
        (external API via the job queue), and calls `record_saved`
        only after the external call succeeds. If the approver
        confirms a hash (`expected_payload_hash`) it must be the
        pending payload's hash exactly -- approving a different
        payload than the one presented is a conflict, not a boolean.
        """
        with self._lock:
            approval = self._approvals.get(approval_id)
            if approval is None:
                raise KeyError(approval_id)
            if expected_payload_hash is not None and not \
                    hmac.compare_digest(expected_payload_hash,
                                        approval.payload_hash):
                raise ApprovalConflict(
                    "expected_payload_hash does not match the pending "
                    "approval payload")
            if approval.status == "superseded":
                raise ApprovalConflict(
                    "approval was superseded by a changed choice")
            if approval.status != "pending":
                # Idempotent repeat of the same decision; the opposite
                # decision after the fact is a conflict.
                if (approval.status == "approved") == approve:
                    return approval
                raise ApprovalConflict(
                    f"approval already {approval.status}")
            approval.status = "approved" if approve else "rejected"
            approval.decided_by = approver
            approval.decided_at = datetime.now(timezone.utc).isoformat()
            if approve:
                # Bind the decision to the hash, not to a boolean.
                approval.approved_payload_hash = approval.payload_hash
            approval.version += 1
            if not approve:
                approval.execution_status = "rejected"
            return approval

    def record_saved(self, approval: Approval,
                     external_result: dict | None = None) -> dict:
        """Save the request after the external API accepted it.
        Idempotent: a repeat returns the existing saved record."""
        with self._lock:
            for saved in self.saved_requests:
                if saved["approval_id"] == approval.approval_id:
                    return saved
            saved = {
                "request_id": f"req-{uuid.uuid4().hex[:12]}",
                "approval_id": approval.approval_id,
                "approval_request_id": approval.request_id,
                "case_id": approval.case_id,
                "customer_id": approval.customer_id,
                "order_id": approval.order_id,
                "sku": approval.sku,
                "reason": approval.reason,
                "action": approval.action,
                "payload_hash": approval.payload_hash,
                "approved_payload_hash": approval.approved_payload_hash,
                "action_fingerprint": approval.fingerprint,
                "status": "saved",
                "approved_by": approval.decided_by,
                "saved_at": datetime.now(timezone.utc).isoformat(),
                "external_request_id": (external_result or {}).get(
                    "external_request_id"),
            }
            self.saved_requests.append(saved)
            approval.saved_request_id = saved["request_id"]
            approval.external_request_id = saved["external_request_id"]
            approval.execution_status = "completed"
            approval.version += 1
            return saved

    def reset(self) -> None:
        with self._lock:
            self._approvals.clear()
            self.saved_requests.clear()
