"""Latency/token controls: model routing, output caps, cost per successful answer."""
from dataclasses import dataclass
@dataclass
class Route:
    model: str; max_output_tokens: int; stream: bool; reason: str
def route(query, context_chunks):
    words = len(query.split())
    if words <= 12 and context_chunks <= 5:
        return Route("small-fast", 300, True, "simple grounded lookup")
    return Route("large-reasoning", 800, True, "complex synthesis")
PRICE_PER_1K = {"small-fast": 0.15, "large-reasoning": 2.50}  # illustrative dollars
def estimate_cost(model, input_tokens, output_tokens):
    return round((input_tokens + output_tokens)/1000 * PRICE_PER_1K[model], 6)
def count_tokens(text): return max(1, len(text.split()) * 4 // 3)
def summarise_history(history, keep_last=4):
    if len(history) <= keep_last: return list(history)
    return [f"[summary of {len(history)-keep_last} earlier turns]"] + list(history[-keep_last:])
