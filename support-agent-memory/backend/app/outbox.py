"""Transactional outbox relay: publish events written with state changes.

The write side lives in app/db.py: a state change and its outbox
event commit in the same transaction (append message + update case
under optimistic locking + outbox event), so an event can never be
lost by a crash after the change, and a rolled-back change never
emits one. This relay is the read side: it dispatches pending events
to a publisher and marks each published only after dispatch succeeds.

Delivery is at-least-once and idempotent end to end:
- an event that fails to dispatch stays pending (attempt counted,
  error kept) and is retried on the next relay tick;
- if the relay crashes after dispatch but before marking published,
  the next tick redispatches the same `event_id`, which is the
  consumer's idempotency key -- `IdempotentConsumer` below is the
  local example: it records each event_id once, however many times
  it is delivered;
- marking published is itself idempotent (already-published events
  are never re-marked or redispatched by the relay).

Production: the same relay over Postgres (`SELECT ... FOR UPDATE
SKIP LOCKED` on pending outbox rows) publishing to the real broker /
webhook; locally the publisher is an in-process idempotent consumer.
"""
import threading
from typing import Callable


class IdempotentConsumer:
    """Local publisher/consumer: dedupes on event_id, so redelivery
    after a relay crash has no second effect."""

    def __init__(self):
        self.published: list[dict] = []
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    def __call__(self, event: dict) -> None:
        with self._lock:
            if event["event_id"] in self._seen:
                return  # duplicate delivery: already applied
            self._seen.add(event["event_id"])
            self.published.append(event)

    def reset(self) -> None:
        with self._lock:
            self.published.clear()
            self._seen.clear()


def relay_outbox(db, publisher: Callable[[dict], None], *,
                 limit: int = 50) -> dict:
    """Dispatch pending outbox events, oldest first.

    Returns {published: [event_id...], failed: [{event_id, error}],
    pending: n}. One event's failure does not block the rest; it
    stays pending for the next tick.
    """
    published, failed = [], []
    for event in db.list_outbox(status="pending", limit=limit):
        try:
            publisher(event)
        except Exception as exc:
            db.record_outbox_failure(
                event["event_id"], f"{type(exc).__name__}: {exc}")
            failed.append({"event_id": event["event_id"],
                           "error": f"{type(exc).__name__}: {exc}"})
            continue
        if db.mark_outbox_published(event["event_id"]):
            published.append(event["event_id"])
    return {"published": published, "failed": failed,
            "pending": db.outbox_counts()["pending"]}
