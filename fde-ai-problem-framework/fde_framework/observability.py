"""Step 09 — Make it observable.

Every request carries a correlation ID through spans, structured logs,
metrics and cost accounting, so "what happened on this case, and what did
it cost?" is one lookup. In production these export to OpenTelemetry /
Prometheus; the shapes here are the same.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Span:
    name: str
    correlation_id: str
    duration_ms: float
    attributes: dict = field(default_factory=dict)


@dataclass
class Tracer:
    spans: list[Span] = field(default_factory=list)
    logs: list[dict] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0

    @staticmethod
    def new_correlation_id() -> str:
        return uuid.uuid4().hex[:12]

    @contextmanager
    def span(self, name: str, correlation_id: str, **attributes):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.spans.append(Span(
                name, correlation_id,
                round((time.perf_counter() - start) * 1000, 3), attributes,
            ))

    def log(self, correlation_id: str, event: str, **fields) -> None:
        self.logs.append({"correlation_id": correlation_id, "event": event, **fields})

    def increment(self, metric: str, by: int = 1) -> None:
        self.counters[metric] = self.counters.get(metric, 0) + by

    def record_model_cost(self, tokens: int, cost_per_1k_tokens: float) -> float:
        cost = tokens / 1000 * cost_per_1k_tokens
        self.cost_usd += cost
        return cost

    def trace(self, correlation_id: str) -> list[Span]:
        return [s for s in self.spans if s.correlation_id == correlation_id]

    def latency_ms(self, name: str) -> float:
        durations = sorted(s.duration_ms for s in self.spans if s.name == name)
        return durations[len(durations) // 2] if durations else 0.0  # median

    def summary(self) -> dict:
        return {
            "spans": len(self.spans),
            "counters": dict(self.counters),
            "cost_usd": round(self.cost_usd, 6),
        }

    def logs_json(self) -> str:
        return "\n".join(json.dumps(entry, sort_keys=True) for entry in self.logs)
