"""Step 07 — Engineer failures.

Retries with backoff, a timeout per dependency, a circuit breaker so a dead
dependency fails fast, claim-before-execute idempotency, compensation for
partially completed work, and reconciliation that compares what should
have happened with what did.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

T = TypeVar("T")


class DependencyTimeout(Exception):
    pass


class CircuitOpen(Exception):
    pass


def with_timeout(fn: Callable[[], T], timeout_seconds: float) -> T:
    """Run fn in a thread; raise DependencyTimeout if it overruns."""
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised on caller thread
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        raise DependencyTimeout(f"dependency exceeded {timeout_seconds}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def retry(fn: Callable[[], T], *, attempts: int = 3, backoff_seconds: float = 0.1,
          sleep: Callable[[float], None] = time.sleep) -> T:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retry policy is the point
            last = exc
            if attempt < attempts - 1:
                sleep(backoff_seconds * (2 ** attempt))
    raise last  # type: ignore[misc]


@dataclass
class CircuitBreaker:
    failure_threshold: int = 3
    reset_seconds: float = 30.0
    _failures: int = 0
    _opened_at: float | None = None

    def call(self, fn: Callable[[], T]) -> T:
        if self._opened_at is not None:
            if time.monotonic() - self._opened_at < self.reset_seconds:
                raise CircuitOpen("circuit open: dependency failing, failing fast")
            self._opened_at = None
            self._failures = 0
        try:
            result = fn()
        except Exception:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._opened_at = time.monotonic()
            raise
        self._failures = 0
        return result


@dataclass
class IdempotencyLedger:
    """Claim a key before executing; replays return the recorded result."""

    _results: dict[str, object] = field(default_factory=dict)

    def execute(self, key: str, action: Callable[[], T]) -> tuple[T, bool]:
        if key in self._results:
            return self._results[key], False  # replay: did not run again
        result = action()
        self._results[key] = result
        return result, True


@dataclass
class CompensationStack:
    """Undo completed steps in reverse order when a later step fails."""

    _undo: list[tuple[str, Callable[[], None]]] = field(default_factory=list)

    def record(self, name: str, undo: Callable[[], None]) -> None:
        self._undo.append((name, undo))

    def compensate(self) -> list[str]:
        done = []
        while self._undo:
            name, undo = self._undo.pop()
            undo()
            done.append(name)
        return done


def reconcile(expected: dict[str, float], actual: dict[str, float],
              tolerance: float = 0.01) -> list[dict]:
    """Compare ledger vs reality; return every mismatch as an exception."""
    exceptions = []
    for key in sorted(set(expected) | set(actual)):
        exp, act = expected.get(key), actual.get(key)
        if exp is None or act is None or abs(exp - act) > tolerance:
            exceptions.append({"key": key, "expected": exp, "actual": act})
    return exceptions
