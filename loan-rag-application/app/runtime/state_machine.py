"""Explicit workflow/step state machines. Illegal transitions raise
instead of silently corrupting execution state."""

WORKFLOW_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"processing", "failed", "dead_letter"},
    "processing": {
        "pending_human_review", "needs_information", "failed",
        "dead_letter", "queued",  # stale-worker recovery requeue
    },
    "pending_human_review": {"approved", "rejected", "needs_information"},
    "needs_information": {"queued"},  # resubmission/recovery path
    "failed": {"queued", "dead_letter"},
    "dead_letter": {"queued"},  # only via forced operator recovery
    "approved": set(),   # terminal
    "rejected": set(),   # terminal
}

STEP_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"running", "completed"},  # completed = checkpoint reuse
    "running": {"completed", "failed", "pending"},  # pending = lease reclaim
    "failed": {"pending", "running"},
    "completed": {"pending"},  # only via explicit invalidation/from_step
}

TERMINAL_WORKFLOW_STATES = {"approved", "rejected"}
RECOVERABLE_WORKFLOW_STATES = {"failed", "dead_letter", "processing", "needs_information"}


class IllegalTransition(Exception):
    pass


def validate_transition(kind: str, current: str, target: str) -> None:
    table = WORKFLOW_TRANSITIONS if kind == "workflow" else STEP_TRANSITIONS
    if current == target:
        return
    if target not in table.get(current, set()):
        raise IllegalTransition(f"Illegal {kind} transition: {current} -> {target}")
