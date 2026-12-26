"""Retry classification, backoff, and a circuit breaker.

Shared by agent-step execution (workflow recovery) and the model gateway
(primary -> OpenRouter fallback), so both fail over with the same rules:

- Retry only transient failures: timeouts, connection errors, HTTP 429/5xx.
- Never retry deterministic failures (validation, 4xx other than 429):
  the same input would fail the same way and only burn attempts.
- Backoff is exponential with full jitter, capped, and honours a
  provider's Retry-After hint when present.
- The circuit breaker stops hammering a provider that keeps failing,
  then allows a single half-open probe after a cooldown.
"""
from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import TypeVar

T = TypeVar("T")


class TransientError(Exception):
    """A failure that may succeed on retry (timeout, 429, 5xx, reset)."""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(Exception):
    """A failure retrying cannot fix (bad request, auth, validation)."""


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, TransientError):
        return True
    if isinstance(exc, PermanentError):
        return False
    # Stdlib network/timeout failures are transient by nature.
    return isinstance(exc, (TimeoutError, ConnectionError))


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 0.2
    max_seconds: float = 5.0
    sleep: Callable[[float], None] = time.sleep
    jitter: Callable[[float], float] = field(
        default_factory=lambda: (lambda cap: random.uniform(0, cap))
    )

    def delay_for(self, attempt: int, exc: BaseException | None = None) -> float:
        """Delay before attempt+1. `attempt` is the 1-based failed attempt."""
        retry_after = getattr(exc, "retry_after", None)
        if retry_after is not None:
            return min(float(retry_after), self.max_seconds)
        cap = min(self.max_seconds, self.base_seconds * (2 ** (attempt - 1)))
        return self.jitter(cap) if cap > 0 else 0.0

    def run(self, fn: Callable[[], T], *, on_retry=None) -> T:
        """Run fn, retrying transient failures up to max_attempts total."""
        attempt = 0
        while True:
            attempt += 1
            try:
                return fn()
            except Exception as exc:
                if attempt >= self.max_attempts or not is_transient(exc):
                    raise
                delay = self.delay_for(attempt, exc)
                if on_retry is not None:
                    on_retry(attempt, exc, delay)
                if delay > 0:
                    self.sleep(delay)


class BreakerState(str, Enum):
    CLOSED = "closed"        # normal: calls pass through
    OPEN = "open"            # failing: calls rejected immediately
    HALF_OPEN = "half_open"  # cooldown elapsed: one probe call allowed


class CircuitOpenError(TransientError):
    """Raised instead of calling a provider whose breaker is open."""


class CircuitBreaker:
    """Thread-safe breaker: closed -> open -> half-open probe -> closed."""

    def __init__(
        self,
        name: str,
        failure_threshold: int = 3,
        reset_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.name = name
        self.failure_threshold = max(1, failure_threshold)
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._state = BreakerState.CLOSED
        self._consecutive_failures = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False
        self.total_successes = 0
        self.total_failures = 0
        self.total_rejected = 0

    @property
    def state(self) -> BreakerState:
        with self._lock:
            self._refresh_locked()
            return self._state

    def _refresh_locked(self) -> None:
        if (
            self._state is BreakerState.OPEN
            and self._opened_at is not None
            and self._clock() - self._opened_at >= self.reset_seconds
        ):
            self._state = BreakerState.HALF_OPEN
            self._probe_in_flight = False

    def _acquire(self) -> None:
        with self._lock:
            self._refresh_locked()
            if self._state is BreakerState.OPEN:
                self.total_rejected += 1
                raise CircuitOpenError(
                    f"Circuit breaker open for {self.name}; failing fast to fallback."
                )
            if self._state is BreakerState.HALF_OPEN:
                if self._probe_in_flight:
                    self.total_rejected += 1
                    raise CircuitOpenError(
                        f"Circuit breaker half-open for {self.name}; probe in flight."
                    )
                self._probe_in_flight = True

    def _record_success(self) -> None:
        with self._lock:
            self.total_successes += 1
            self._consecutive_failures = 0
            self._state = BreakerState.CLOSED
            self._opened_at = None
            self._probe_in_flight = False

    def _record_failure(self) -> None:
        with self._lock:
            self.total_failures += 1
            self._consecutive_failures += 1
            self._probe_in_flight = False
            if (
                self._state is BreakerState.HALF_OPEN
                or self._consecutive_failures >= self.failure_threshold
            ):
                self._state = BreakerState.OPEN
                self._opened_at = self._clock()

    def call(self, fn: Callable[[], T]) -> T:
        self._acquire()
        try:
            result = fn()
        except Exception:
            self._record_failure()
            raise
        self._record_success()
        return result

    def status(self) -> dict:
        with self._lock:
            self._refresh_locked()
            return {
                "name": self.name,
                "state": self._state.value,
                "consecutive_failures": self._consecutive_failures,
                "failure_threshold": self.failure_threshold,
                "reset_seconds": self.reset_seconds,
                "total_successes": self.total_successes,
                "total_failures": self.total_failures,
                "total_rejected": self.total_rejected,
            }
