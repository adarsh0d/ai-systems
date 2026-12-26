"""Golden-set evals: recall@K, groundedness, citation accuracy, cache false hits.
Gate releases on these, not on vibes."""
from .retrieval import hybrid_search
def recall_at_k(pipeline, principal, cases, k=5):
    hits = 0
    for query, expected_doc in cases:
        got = [c.doc_id for c, _ in hybrid_search(pipeline.index, principal, query, wide_k=k)]
        hits += int(expected_doc in got)
    return round(hits/max(1, len(cases)), 3)
def run_evals(pipeline, principal, cases):
    grounded = cited = total = 0
    for query, expected_doc in cases:
        a = pipeline.ask(principal, query); total += 1
        grounded += int(a.trace.get("grounded", a.cached))
        cited += int(expected_doc in a.citations)
    return {"cases": total, "recall_at_5": recall_at_k(pipeline, principal, cases),
            "groundedness": round(grounded/max(1, total), 3),
            "citation_accuracy": round(cited/max(1, total), 3),
            "cache_false_hit_guards": pipeline.cache.false_hit_guard}
def gate(report, min_recall=0.8, min_grounded=0.9):
    return report["recall_at_5"] >= min_recall and report["groundedness"] >= min_grounded
