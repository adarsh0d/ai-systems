"""A checkpointed workflow state machine (step 4) with failure handling (step 7).

Transitions are validated against a table, every transition is recorded with
a correlation ID (step 9), and side-effecting steps claim an idempotency key
before executing so a retry never repeats them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum


class State(Enum):
    RECEIVED = "received"
    VALIDATED = "validated"
    EXTRACTED = "extracted"
    CHECKED = "checked"
    HUMAN_REVIEW = "human_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


TRANSITIONS: dict[State, set[State]] = {
    State.RECEIVED: {State.VALIDATED, State.FAILED},
    State.VALIDATED: {State.EXTRACTED, State.FAILED},
    State.EXTRACTED: {State.CHECKED, State.FAILED},
    State.CHECKED: {State.HUMAN_REVIEW, State.APPROVED, State.REJECTED, State.FAILED},
    State.HUMAN_REVIEW: {State.APPROVED, State.REJECTED, State.FAILED},
    State.FAILED: {State.RECEIVED},  # recovery: re-enter from the checkpoint
    State.APPROVED: set(),
    State.REJECTED: set(),
}


class InvalidTransition(Exception):
    pass


@dataclass
class Event:
    correlation_id: str
    from_state: State
    to_state: State
    reason: str


@dataclass
class Workflow:
    """One case moving through the machine. Tenant is fixed at creation."""

    tenant_id: str
    case_id: str
    state: State = State.RECEIVED
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    events: list[Event] = field(default_factory=list)
    _executed_keys: set[str] = field(default_factory=set)

    def transition(self, to_state: State, reason: str = "") -> None:
        if to_state not in TRANSITIONS[self.state]:
            raise InvalidTransition(f"{self.state.value} -> {to_state.value} is not allowed")
        self.events.append(Event(self.correlation_id, self.state, to_state, reason))
        self.state = to_state

    def execute_once(self, idempotency_key: str, action) -> bool:
        """Run a side effect at most once per key. Returns False on replay."""
        if idempotency_key in self._executed_keys:
            return False
        self._executed_keys.add(idempotency_key)  # claim before executing
        action()
        return True

    def checkpoint(self) -> dict:
        """Serialise the case so a crashed worker can resume it exactly."""
        return {
            "tenant_id": self.tenant_id,
            "case_id": self.case_id,
            "state": self.state.value,
            "correlation_id": self.correlation_id,
            "events": [
                {"from": e.from_state.value, "to": e.to_state.value, "reason": e.reason}
                for e in self.events
            ],
            "executed_keys": sorted(self._executed_keys),
        }

    @classmethod
    def restore(cls, checkpoint: dict) -> "Workflow":
        workflow = cls(
            tenant_id=checkpoint["tenant_id"],
            case_id=checkpoint["case_id"],
            state=State(checkpoint["state"]),
            correlation_id=checkpoint["correlation_id"],
        )
        workflow.events = [
            Event(checkpoint["correlation_id"], State(e["from"]), State(e["to"]), e["reason"])
            for e in checkpoint["events"]
        ]
        workflow._executed_keys = set(checkpoint["executed_keys"])
        return workflow

    def trace(self) -> list[str]:
        return [
            f"{e.correlation_id} {e.from_state.value} -> {e.to_state.value} {e.reason}".strip()
            for e in self.events
        ]
