"""Observability: one trace record per chat turn.

Each turn records trace id, request id, session/case/customer ids,
mode, latency (time), time-to-first-token, estimated input/output
tokens, estimated cost, tools used (name/order/status per tool call),
PII redactions, guardrail violations, fallback + human-handoff use,
the resolution outcome, how identity was authenticated, and error.
Per-stage spans (auth / db / llm / tool / workflow) with durations and
statuses show where time went and which stage failed. Traces are
kept in a bounded in-memory ring buffer and exposed via GET /traces and
GET /metrics (production would ship them to a tracing backend instead).
Token counts are a chars/4 estimate; cost uses configurable per-1K rates
and is $0 in demo mode.
"""
import os
import statistics
import threading
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def _rate(env: str, default: float) -> float:
    try:
        return float(os.getenv(env, default))
    except ValueError:
        return default


@dataclass
class Trace:
    trace_id: str
    session_id: str
    mode: str
    status: str = "ok"                 # ok | fallback | blocked | error
    case_id: str | None = None
    customer_id: str | None = None
    latency_ms: float = 0.0
    ttft_ms: float | None = None       # time to first token
    input_tokens_est: int = 0
    output_tokens_est: int = 0
    cost_usd_est: float = 0.0
    pii_redactions: int = 0
    tools_used: list[dict] = field(default_factory=list)
    human_handoff: bool = False
    violations: list[str] = field(default_factory=list)
    error: str | None = None
    request_id: str | None = None
    auth_method: str = "none"   # verified_session|legacy_demo|none
    resolution: str | None = None  # choice + approval/execution state
    spans: list[dict] = field(default_factory=list)

    def span(self, name: str, duration_ms: float, status: str = "ok",
             detail: str | None = None) -> None:
        """Record one stage span (auth/db/llm/tool/workflow/...).
        Details must already be PII-redacted by the caller."""
        self.spans.append({"name": name,
                           "duration_ms": round(duration_ms, 2),
                           "status": status, "detail": detail})
    started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def finish_cost(self) -> None:
        if self.mode != "llm":
            self.cost_usd_est = 0.0
            return
        in_rate = _rate("COST_PER_1K_INPUT_TOKENS", 0.00015)
        out_rate = _rate("COST_PER_1K_OUTPUT_TOKENS", 0.0006)
        self.cost_usd_est = round(
            self.input_tokens_est / 1000 * in_rate
            + self.output_tokens_est / 1000 * out_rate, 6)

    def public(self) -> dict:
        return asdict(self)


def new_trace(session_id: str, mode: str, **kw) -> Trace:
    return Trace(trace_id=uuid.uuid4().hex[:16], session_id=session_id,
                 mode=mode, **kw)


class TraceStore:
    def __init__(self, capacity: int = 500) -> None:
        self._traces: deque[Trace] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def add(self, trace: Trace) -> Trace:
        trace.finish_cost()
        with self._lock:
            self._traces.append(trace)
        return trace

    def list(self, limit: int = 50, session_id: str | None = None) -> list[dict]:
        with self._lock:
            traces = list(self._traces)
        if session_id:
            traces = [t for t in traces if t.session_id == session_id]
        return [t.public() for t in reversed(traces[-limit:])]

    def get(self, trace_id: str) -> dict | None:
        with self._lock:
            for trace in self._traces:
                if trace.trace_id == trace_id:
                    return trace.public()
        return None

    def metrics(self) -> dict:
        with self._lock:
            traces = list(self._traces)
        latencies = sorted(t.latency_ms for t in traces)
        def pct(p: float) -> float:
            if not latencies:
                return 0.0
            idx = min(len(latencies) - 1,
                       max(0, int(round(p / 100 * len(latencies))) - 1))
            return round(latencies[idx], 1)
        errors = sum(1 for t in traces if t.status in ("error", "fallback"))
        return {
            "turns": len(traces),
            "errors_or_fallbacks": errors,
            "error_rate": round(errors / len(traces), 4) if traces else 0.0,
            "blocked_by_guardrail": sum(1 for t in traces
                                        if t.status == "blocked"),
            "latency_ms_p50": pct(50),
            "latency_ms_p95": pct(95),
            "latency_ms_mean": round(statistics.mean(latencies), 1)
                               if latencies else 0.0,
            "input_tokens_est_total": sum(t.input_tokens_est for t in traces),
            "output_tokens_est_total": sum(t.output_tokens_est for t in traces),
            "cost_usd_est_total": round(sum(t.cost_usd_est for t in traces), 6),
            "pii_redactions_total": sum(t.pii_redactions for t in traces),
            "tool_calls_total": sum(len(t.tools_used) for t in traces),
            "tool_calls_blocked": sum(
                1 for t in traces for tool in t.tools_used
                if tool.get("status") == "blocked"),
            "human_handoffs": sum(1 for t in traces if t.human_handoff),
            "span_failures": sum(
                1 for t in traces for sp in t.spans
                if sp.get("status") not in ("ok", "proposed")),
            "spans_by_stage": {
                stage: sum(1 for t in traces for sp in t.spans
                           if sp.get("name", "").split(":")[0] == stage)
                for stage in ("auth", "db", "llm", "tool", "workflow")},
            "auth_methods": {
                m: sum(1 for t in traces if t.auth_method == m)
                for m in ("verified_session", "legacy_demo", "none")},
            "resolutions": sorted({t.resolution for t in traces
                                   if t.resolution}),
        }

    def reset(self) -> None:
        with self._lock:
            self._traces.clear()
