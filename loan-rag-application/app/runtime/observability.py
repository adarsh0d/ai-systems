"""Observability: trace context, structured logs, metrics, persisted spans.

- Every request/workflow run carries a trace_id (contextvar) echoed in
  response headers, audit records, spans, and logs, so one ID joins the
  whole story.
- Logs are single-line JSON with PII/secret redaction.
- Metrics are in-process counters/histogram summaries exposed as
  Prometheus text at /metrics (administrator only, no tenant labels, so
  no cross-tenant leakage). Production: scrape per replica or export
  OpenTelemetry; the span table is the local trace store.
"""
from __future__ import annotations

import contextvars
import json
import logging
import threading
import time
import uuid
from collections import defaultdict

from app.runtime.security import sanitize

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "trace_id", default=""
)
logger = logging.getLogger("loan_rag")


def new_trace_id() -> str:
    trace_id = uuid.uuid4().hex
    trace_id_var.set(trace_id)
    return trace_id


def current_trace_id() -> str:
    return trace_id_var.get() or new_trace_id()


def log_event(event: str, **fields) -> None:
    record = {
        "event": event,
        "trace_id": trace_id_var.get(),
        "ts": time.time(),
        **sanitize(fields),
    }
    logger.info(json.dumps(record, default=str))


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple], float] = defaultdict(float)
        self._histograms: dict[tuple[str, tuple], list] = defaultdict(
            lambda: [0, 0.0]  # count, sum_seconds
        )

    @staticmethod
    def _key(name: str, labels: dict | None):
        return name, tuple(sorted((labels or {}).items()))

    def inc(self, name: str, labels: dict | None = None, amount: float = 1.0):
        with self._lock:
            self._counters[self._key(name, labels)] += amount

    def observe_seconds(self, name: str, seconds: float, labels: dict | None = None):
        with self._lock:
            entry = self._histograms[self._key(name, labels)]
            entry[0] += 1
            entry[1] += seconds

    @staticmethod
    def _format_labels(labels: tuple) -> str:
        if not labels:
            return ""
        inner = ",".join(f'{k}="{v}"' for k, v in labels)
        return "{" + inner + "}"

    def prometheus_text(self) -> str:
        lines: list[str] = []
        with self._lock:
            for (name, labels), value in sorted(self._counters.items()):
                lines.append(f"{name}{self._format_labels(labels)} {value}")
            for (name, labels), (count, total) in sorted(self._histograms.items()):
                lines.append(f"{name}_count{self._format_labels(labels)} {count}")
                lines.append(f"{name}_sum{self._format_labels(labels)} {total:.6f}")
        return "\n".join(lines) + ("\n" if lines else "")

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "counters": {
                    f"{name}{self._format_labels(labels)}": value
                    for (name, labels), value in sorted(self._counters.items())
                },
                "histograms": {
                    f"{name}{self._format_labels(labels)}": {
                        "count": count, "sum_seconds": round(total, 6),
                        "avg_seconds": round(total / count, 6) if count else None,
                    }
                    for (name, labels), (count, total) in sorted(self._histograms.items())
                },
            }


metrics = Metrics()


def record_span(session, *, workflow_id, tenant_id, span_name, status="ok",
                duration_ms=None, attributes=None) -> None:
    """Persist a span inside the caller's transaction."""
    from app.infrastructure.database import SpanRecord

    session.add(SpanRecord(
        id=str(uuid.uuid4()),
        workflow_id=workflow_id,
        tenant_id=tenant_id,
        trace_id=current_trace_id(),
        span_name=span_name,
        status=status,
        duration_ms=duration_ms,
        attributes=sanitize(attributes or {}),
    ))
