# Production RAG — FDE Interview Platform

One integrated system answering the four senior FDE / AI engineer RAG questions,
in code rather than theory:

1. **Design RAG for 1M users** — ingestion decoupled from serving, tenant +
   role permission filtering *before* ranking, hybrid BM25 + vector retrieval
   with RRF fusion, reranking, cited answers.
2. **Latency & tokens** — per-stage tracing, retrieve wide (20) / send narrow
   (5), deduped context, model routing (small vs large), output caps,
   cost per successful answer.
3. **Semantic caching** — similarity is only a signal; every hit re-validates
   tenant, role scope, corpus version and TTL. Threshold tuned on labelled
   equivalent vs near-miss pairs with a zero-false-hit preference.
4. **Production monitoring** — one request ID across cache / retrieve /
   rerank / generate / validate, p50/p95 latency, groundedness, citation
   accuracy, recall@K, actionable alerts. HTTP 200 can still be wrong.

Answer framework for every design question: clarify → architect → justify
trade-offs → walk through failures → define measurable outcomes.

## Architecture

```
INGESTION (async, independently scalable)
  upload/integration -> queue (idempotency key) -> extract -> chunk (overlap)
    -> embed -> versioned index (tenant/role payload) ; retry -> dead-letter

QUERY (latency-critical)
  auth principal -> semantic cache (validated) -> hybrid search (permission
  filter first) -> rerank 20->5 -> model router -> generate (grounded, cited)
  -> validate citations -> trace + metrics -> cache store
```

## Run it (offline, no API key)

```bash
python examples/demo.py
python -m unittest discover -s tests -v
```

Core is standard-library only: deterministic hashing embeddings and an
extractive generator stand in behind the same interfaces a real embedding
model / LLM would use. That keeps every production control — isolation,
cache validation, routing, tracing, evals — testable without credentials.

## Serve it

```bash
pip install -r requirements.txt
uvicorn app:app --port 8000
curl -X POST localhost:8000/ingest -H 'x-tenant: acme' -H 'content-type: application/json' \
  -d '{"doc_id":"pw","title":"Password","text":"Employees reset a forgotten password from the recovery page."}'
curl -X POST localhost:8000/ask -H 'x-tenant: acme' -H 'content-type: application/json' \
  -d '{"query":"How do employees reset a forgotten password?"}'
curl localhost:8000/metrics
```

Demo auth uses `x-tenant` / `x-user` / `x-roles` headers; in production the
gateway verifies JWTs and passes the resolved principal — never trust a
tenant ID from the request body.

## Production mapping

| Here | Production |
|---|---|
| `IngestionQueue` | Kafka/SQS + worker fleet, DLQ, backoff |
| `VectorIndex` | Qdrant/Pinecone/Azure AI Search, sharded, replicas |
| hashing embedder | embedding API/model, batched |
| extractive `generate()` | LLM with streaming, provider routing/fallback |
| `SemanticCache` | Redis vector cache, same validation rules |
| `Trace`/`Metrics` | OpenTelemetry + Prometheus/Grafana + Langfuse |
| document metadata | PostgreSQL with versions + processing status |

## Layout

- `rag/ingestion.py` queue, chunking, idempotency, DLQ, versioned index
- `rag/retrieval.py` BM25 + vector hybrid search, RRF, rerank/dedupe
- `rag/cache.py` validated semantic cache + threshold tuning
- `rag/routing.py` model routing, token/cost accounting, history summary
- `rag/observability.py` traces, p50/p95, cost per success, alerts
- `rag/evals.py` recall@K, groundedness, citation accuracy, release gate
- `rag/pipeline.py` end-to-end query path
- `app.py` FastAPI layer · `tests/` 19 tests · `docs/DEPLOYMENT.md`

## Limitations (honest)

- Embeddings/generator are offline stand-ins; answer quality is not a claim
  about any real model. Swap providers behind the same interfaces.
- In-memory index/cache: no persistence, sharding or multi-replica behaviour.
- Prices in `routing.py` are illustrative; wire real provider pricing.
- No load test at 1M-user scale; scaling claims are architectural, with the
  stateless API + queue + sharded index path documented in DEPLOYMENT.md.
