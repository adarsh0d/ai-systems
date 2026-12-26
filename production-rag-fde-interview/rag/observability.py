"""One request ID across embed/retrieve/rerank/generate/validate.
HTTP 200 can still be wrong, so quality + cost ride on the same trace."""
import time, uuid
from contextlib import contextmanager
class Trace:
    def __init__(self):
        self.request_id = uuid.uuid4().hex[:12]; self.spans = []; self.attrs = {}
    @contextmanager
    def span(self, name):
        start = time.perf_counter()
        try: yield
        finally: self.spans.append((name, round((time.perf_counter()-start)*1000, 3)))
    def set(self, **kw): self.attrs.update(kw)
    def total_ms(self): return round(sum(ms for _, ms in self.spans), 3)
    def to_dict(self):
        return {"request_id": self.request_id, "spans_ms": dict(self.spans),
                "total_ms": self.total_ms(), **self.attrs}

def percentile(values, p):
    if not values: return 0.0
    s = sorted(values); k = min(len(s)-1, int(round(p/100*(len(s)-1)))); return s[k]

class Metrics:
    def __init__(self): self.latencies, self.costs, self.successes, self.requests = [], [], 0, 0
    def record(self, trace, cost, success):
        self.requests += 1; self.latencies.append(trace.total_ms()); self.costs.append(cost)
        self.successes += int(success)
    def summary(self):
        return {"requests": self.requests, "p50_ms": percentile(self.latencies, 50),
                "p95_ms": percentile(self.latencies, 95),
                "cost_per_successful_answer": round(sum(self.costs)/max(1, self.successes), 6),
                "success_rate": round(self.successes/max(1, self.requests), 3)}
def alerts(summary, p95_sla_ms=2000, min_success=0.9):
    out = []
    if summary["p95_ms"] > p95_sla_ms: out.append("p95 latency above SLA: inspect slowest span")
    if summary["success_rate"] < min_success: out.append("success rate drop: check retrieval/groundedness")
    return out
