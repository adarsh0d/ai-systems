"""Reliability: per-session rate limiting and stream timeouts with fallback.

- RateLimiter: sliding-window limit per key (session id, falling back to
  client IP). Over the limit -> HTTP 429 with Retry-After.
- stream_with_fallback: wraps the model stream with a per-chunk timeout and
  an overall deadline. If the model errors, stalls, or returns nothing, the
  customer still gets a complete, honest fallback (backup) reply (appended
  after any partial text already streamed) instead of a hung or empty
  stream, and the conversation is handed to a person: a handoff record is
  queued (HandoffStore, GET /handoffs) so a support person takes over with
  the case summary intact.

Settings are read from the environment at startup and kept in a mutable
object so tests (and operators) can tune them without a restart.
"""
import asyncio
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import AsyncIterator, Callable

FALLBACK_REPLY = (
    "Sorry, I hit a problem generating that reply. Your case details are "
    "saved in my summary, and I have handed this conversation to a "
    "support person who will take over from here.")


@dataclass
class Settings:
    rate_limit_per_minute: int = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))
    stream_chunk_timeout_s: float = float(
        os.getenv("STREAM_CHUNK_TIMEOUT_SECONDS", "15"))
    stream_total_timeout_s: float = float(
        os.getenv("STREAM_TOTAL_TIMEOUT_SECONDS", "60"))


settings = Settings()


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, limit: int | None = None,
              window_s: float = 60.0) -> tuple[bool, int]:
        """Record a hit. Returns (allowed, retry_after_seconds)."""
        limit = settings.rate_limit_per_minute if limit is None else limit
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < window_s]
            if len(hits) >= limit:
                retry = int(window_s - (now - hits[0])) + 1 if hits else 1
                self._hits[key] = hits
                return False, retry
            hits.append(now)
            self._hits[key] = hits
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


async def stream_with_fallback(
        source: Callable[[], AsyncIterator[str]],
        on_first_token: Callable[[], None] | None = None,
) -> AsyncIterator[tuple[str, dict]]:
    """Yield (chunk, meta) where meta reports fallback/error at the end.

    Chunks are yielded as they arrive; the final item is ("", meta) with
    meta = {"fallback": bool, "error": str | None, "chunks": int}.
    """
    meta = {"fallback": False, "error": None, "chunks": 0}
    deadline = time.monotonic() + settings.stream_total_timeout_s
    iterator = source().__aiter__()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("stream exceeded total timeout")
            timeout = min(settings.stream_chunk_timeout_s, remaining)
            try:
                chunk = await asyncio.wait_for(iterator.__anext__(), timeout)
            except StopAsyncIteration:
                break
            if meta["chunks"] == 0 and on_first_token:
                on_first_token()
            meta["chunks"] += 1
            yield chunk, meta
    except Exception as exc:  # model error, stall, or deadline
        meta["fallback"] = True
        meta["error"] = f"{type(exc).__name__}: {exc}"
    if meta["chunks"] == 0 and not meta["fallback"]:
        meta["fallback"] = True
        meta["error"] = "empty model response"
    if meta["fallback"]:
        prefix = " " if meta["chunks"] else ""
        for word in (prefix + FALLBACK_REPLY).split(" "):
            yield word + " ", meta
    yield "", meta


class HandoffStore:
    """Queue of conversations handed to a person after a fallback.

    Production would create a ticket / route to the support desk; here
    the record (session, case, customer, reason) is the handoff.
    """

    def __init__(self) -> None:
        self._handoffs: list[dict] = []
        self._lock = threading.Lock()

    def create(self, *, session_id: str, case_id: str | None,
               customer_id: str | None, reason: str | None) -> dict:
        record = {
            "handoff_id": f"handoff-{uuid.uuid4().hex[:12]}",
            "session_id": session_id, "case_id": case_id,
            "customer_id": customer_id, "reason": reason,
            "status": "waiting_for_person",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._handoffs.append(record)
        return record

    def list(self) -> list[dict]:
        with self._lock:
            return list(reversed(self._handoffs))

    def reset(self) -> None:
        with self._lock:
            self._handoffs.clear()
