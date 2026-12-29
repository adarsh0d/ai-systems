"""Demo drill: one query, every strategy, then the eval table.

Run: python scripts/demo.py   (no API key, fully offline)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chunking import STRATEGIES, chunk_corpus
from app.corpus import DOCUMENTS
from app.evaluate import evaluate_all, format_table, gate
from app.retrieval import TfidfIndex

QUERY = "How long does a verified data deletion request take?"


def main() -> None:
    print("CHUNKING STRATEGIES -- same corpus, same queries, measured")
    print(f"corpus: {len(DOCUMENTS)} policy/support docs (headings, table, code)")
    print("embeddings: TF-IDF stand-in, offline, no API key\n")

    print(f'one query through every strategy: "{QUERY}"')
    print("(evidence needed: \"within 30 days of identity verification\" --")
    print(" note three different docs also say \"30 days\")\n")
    for strategy in STRATEGIES:
        indexed, parents = chunk_corpus(strategy, DOCUMENTS)
        top, score = TfidfIndex(indexed).search(QUERY, k=1)[0]
        returned = parents[top.parent_id] if top.parent_id else top
        snippet = " ".join(returned.text.split())[:150]
        print(f"[{strategy}] top hit {returned.doc_id} > {returned.section} "
              f"(score {score:.3f}, {len(returned.text)} chars returned)")
        print(f"    {snippet}...")

    print("\nretrieval eval -- 14 golden queries, hit = evidence span whole")
    print("in a retrieved chunk:\n")
    results = evaluate_all()
    print(format_table(results))
    for r in results:
        if r.misses:
            print(f"\n{r.strategy} misses: {'; '.join(r.misses)}")
    print(f"\neval gate (best recall@3 >= 0.75): "
          f"{'PASS' if gate(results) else 'FAIL'}")
    print("\nread: chunk size is a trade -- small chunks match precisely but")
    print("can cut the evidence; big chunks keep evidence but cost context")
    print("and dilute the match. Structure/context/parent-child buy the")
    print("evidence back without giving up precise matching.")


if __name__ == "__main__":
    main()
