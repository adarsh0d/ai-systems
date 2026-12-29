"""Retrieval eval: same corpus, same golden queries, every strategy.

Hit = the golden evidence span appears whole (whitespace-normalised) in a
retrieved chunk. For parent-child the returned parent is what is checked --
that is what the model would actually see, and its size is the cost.

Metrics per strategy: indexed chunk count, avg indexed chunk chars / approx
tokens, avg returned chars (context cost per hit slot), recall@3, MRR over
the full ranking.
"""
from __future__ import annotations

from dataclasses import dataclass

from .chunking import STRATEGIES, Chunk, chunk_corpus
from .corpus import DOCUMENTS, GOLDEN_QUERIES, Document, GoldenQuery
from .retrieval import TfidfIndex, normalise

K = 3
RECALL_GATE = 0.75  # best strategy must clear this or CI fails


@dataclass
class StrategyResult:
    strategy: str
    indexed_chunks: int
    parents: int
    avg_chunk_chars: float
    avg_chunk_tokens: float
    avg_returned_chars: float
    recall_at_k: float
    mrr: float
    misses: list[str]


def _returned(chunk: Chunk, parents: dict[str, Chunk]) -> Chunk:
    return parents[chunk.parent_id] if chunk.parent_id else chunk


def evaluate_strategy(strategy: str, docs: list[Document] = DOCUMENTS,
                      queries: list[GoldenQuery] = GOLDEN_QUERIES,
                      k: int = K) -> StrategyResult:
    indexed, parents = chunk_corpus(strategy, docs)
    index = TfidfIndex(indexed)
    hits, reciprocal_ranks, misses = 0, [], []
    returned_chars: list[int] = []
    for golden in queries:
        # Full ranking for MRR; top-k (deduped by returned chunk) for recall.
        ranking = index.search(golden.query, k=len(indexed))
        seen: set[str] = set()
        returned_ranking: list[Chunk] = []
        for chunk, _score in ranking:
            ret = _returned(chunk, parents)
            if ret.chunk_id not in seen:
                seen.add(ret.chunk_id)
                returned_ranking.append(ret)
        evidence = normalise(golden.evidence)
        first_hit_rank = next(
            (rank for rank, ret in enumerate(returned_ranking, start=1)
             if evidence in normalise(ret.text)), None)
        reciprocal_ranks.append(1.0 / first_hit_rank if first_hit_rank else 0.0)
        top = returned_ranking[:k]
        returned_chars += [len(ret.text) for ret in top]
        if first_hit_rank is not None and first_hit_rank <= k:
            hits += 1
        else:
            misses.append(golden.query)
    n = len(queries)
    return StrategyResult(
        strategy=strategy,
        indexed_chunks=len(indexed),
        parents=len(parents),
        avg_chunk_chars=sum(len(c.text) for c in indexed) / len(indexed),
        avg_chunk_tokens=sum(c.approx_tokens for c in indexed) / len(indexed),
        avg_returned_chars=sum(returned_chars) / len(returned_chars),
        recall_at_k=hits / n,
        mrr=sum(reciprocal_ranks) / n,
        misses=misses,
    )


def evaluate_all() -> list[StrategyResult]:
    return [evaluate_strategy(s) for s in STRATEGIES]


def format_table(results: list[StrategyResult]) -> str:
    header = (f"{'strategy':<14} {'chunks':>6} {'avg chars':>9} "
              f"{'avg tok':>7} {'ret chars':>9} {'recall@3':>8} {'MRR':>6}")
    lines = [header, "-" * len(header)]
    for r in results:
        chunks = f"{r.indexed_chunks}" + (f"+{r.parents}p" if r.parents else "")
        lines.append(
            f"{r.strategy:<14} {chunks:>6} {r.avg_chunk_chars:>9.0f} "
            f"{r.avg_chunk_tokens:>7.0f} {r.avg_returned_chars:>9.0f} "
            f"{r.recall_at_k:>8.3f} {r.mrr:>6.3f}")
    return "\n".join(lines)


def gate(results: list[StrategyResult]) -> bool:
    return max(r.recall_at_k for r in results) >= RECALL_GATE


if __name__ == "__main__":
    results = evaluate_all()
    print(format_table(results))
    for r in results:
        if r.misses:
            print(f"\n{r.strategy} misses ({len(r.misses)}):")
            for miss in r.misses:
                print(f"  - {miss}")
    print(f"\ngate: best recall@3 >= {RECALL_GATE} -> "
          f"{'PASS' if gate(results) else 'FAIL'}")
    raise SystemExit(0 if gate(results) else 1)
