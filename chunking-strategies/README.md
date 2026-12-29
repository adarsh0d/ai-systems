# Chunking Strategies, Measured

Your RAG quality is decided before the model is called — by how you cut the
documents. This system implements six chunking strategies over the **same**
corpus, asks the **same** 14 golden queries, and measures what each strategy
actually retrieves. No API key, fully offline.

| # | Strategy | Idea |
| --- | --- | --- |
| 1 | Fixed-size | 220 chars, 30 overlap, blind cuts. The baseline. |
| 2 | Recursive | Split paragraph → line → sentence → word, merge to 240 chars. |
| 3 | Semantic | New chunk where a sentence stops resembling the chunk so far. |
| 4 | Structure-aware | Markdown headings define chunks; heading stays with its text. |
| 5 | Parent-child | Index 160-char children, return the whole parent section. |
| 6 | Contextual | Recursive chunks with `[Title > Section]` prepended before embedding. |

**Late chunking** is deliberately an interface stub (`late_chunking()` raises
with an explanation): it embeds the whole document with a long-context
embedding model and pools per-token vectors per chunk, which TF-IDF cannot
stand in for honestly. Contextual headers are the cheap approximation that
runs anywhere.

## Architecture

```mermaid
flowchart LR
  DOCS[5 policy/support docs<br/>headings, table, code] --> CH{6 chunkers}
  CH --> IDX[TF-IDF index<br/>stand-in for embeddings]
  Q[14 golden queries<br/>+ expected evidence span] --> IDX
  IDX --> RET[Top-3 retrieved<br/>parent for parent-child]
  RET --> EVAL[Recall@3, MRR,<br/>chunk count, avg size,<br/>returned-context cost]
  EVAL --> GATE[Eval gate<br/>best recall@3 >= 0.75]
```

A hit means the golden **evidence span appears whole** in a retrieved chunk.
A chunk that cuts the span in half does not count, even if it is about the
right section — the model cannot quote evidence it was never given.

## Results (real run, `demo-output.txt`)

```text
strategy       chunks avg chars avg tok ret chars recall@3    MRR
-----------------------------------------------------------------
fixed              34       202      34       205    0.857  0.804
recursive          36       192      32       199    1.000  0.929
semantic           37       162      27       172    0.857  0.804
structure          19       306      51       311    1.000  0.964
parent-child   106+19p        55       9       314    1.000  0.917
contextual         36       237      38       242    1.000  0.929
```

What this says, honestly:

- **Fixed-size cuts evidence.** It misses the gift-card and refund-timing
  answers — the spans were sliced across a boundary or diluted. Cheapest to
  implement, first to break.
- **Recursive is the strong default.** Respecting paragraph/sentence
  boundaries costs nothing and recovers full recall here.
- **Semantic underperforms on structured docs** (with this word-overlap
  stand-in): it is heading-blind, fragments into small chunks, and misses the
  same two queries as fixed. With real embeddings it improves on unstructured
  prose — measure on *your* corpus, don't trust the label.
- **Structure-aware wins when documents have structure.** Fewest chunks, best
  MRR: the heading travels with the text, and the retention table stays
  attached to its heading. Cost: bigger chunks, more context per hit.
- **Parent-child buys recall with context.** Tiny children match precisely,
  parents carry the evidence — but you index 106 children + 19 parents and
  return ~314 chars per hit instead of ~199.
- **Contextual headers tied recursive here** (same recall/MRR, +43 chars per
  chunk). The header only helps when chunks are orphans whose body lacks the
  title/section words; on this corpus the bodies mostly contain them. It is
  cheap insurance, not magic — and the header is only as good as your
  metadata.

Chunk sizes here are scaled down (hundreds of chars) so boundaries are
visible on a 5-document corpus. In production the same decision happens at
256–1,024 tokens; the trade-offs are identical.

## When to use which

- **No structure, quick prototype:** recursive. Never raw fixed-size unless
  the text is uniform (logs, transcripts with timestamps).
- **Docs with headings/tables/code (policies, wikis, manuals):**
  structure-aware first; split oversize sections recursively, repeat the
  heading.
- **Answers need surrounding context but matching needs precision**
  (support, legal): parent-child, and budget the returned-context cost.
- **Many similar documents, ambiguous chunks** ("30 days" in three policies):
  contextual headers, generated from metadata or an LLM summary per chunk.
- **Long unstructured prose, topic drift:** semantic — with real embeddings,
  and only if your eval beats recursive.
- **Long-context embedding model available:** evaluate late chunking against
  contextual; it is the principled version of the same idea.

Whatever you pick: golden queries with expected evidence, recall@k + MRR in
CI, and re-run when the corpus or chunker changes. Chunking is a measured
decision, not a library default.

## Run it

```bash
python scripts/demo.py        # one query x 6 strategies + eval table
python -m app.evaluate        # eval only; exit 1 if the gate fails
pip install pytest && python -m pytest -q   # 13 tests
python scripts/scan_secrets.py              # credential-literal scan
docker compose up --build     # same demo in a container
```

No environment variables and no API keys: retrieval is TF-IDF, a labelled
stand-in for an embedding model + vector DB. Swap `TfidfIndex`
(`app/retrieval.py`) for real embeddings in production; the chunkers and the
eval harness do not change.

## Deployment notes

This is an offline batch/eval component, not a service: in production the
chunker runs in your ingestion pipeline (re-chunk + re-embed on document
change, version the index, keep chunk → document/section/offset provenance
for citations), and `app/evaluate.py` runs in CI as the gate. The Dockerfile
packages the demo + tests; there is nothing to expose on a port.

## Honest limits

- TF-IDF and word-overlap semantic similarity are stand-ins. Absolute numbers
  will move with real embeddings; the *method* (same corpus, same queries,
  evidence-span hits, cost columns) is the deliverable.
- 5 documents / 14 queries is a teaching corpus, not a benchmark. Production
  golden sets need hundreds of queries sampled from real traffic, including
  queries with no answer in the corpus.
- No reranker, no hybrid (BM25 + vector) retrieval, no query rewriting — each
  interacts with chunk size and deserves its own measurement.
- Approx tokens = whitespace word count, not a model tokenizer.
- Late chunking is stubbed, not implemented (see top).
