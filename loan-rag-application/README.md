# Loan RAG Application

A runnable loan-analysis application built from the uploaded Loan Intelligence
Platform v1, extended into a proper RAG system:

document indicator checks → **hybrid policy RAG with citations** → deterministic
DTI calculation → compliance checks → human review → audit history.

**No external model and no credential of any kind is required or stored.**
Embeddings are deterministic hashing vectors and answers are extractive, so
every answer is traceable to cited policy chunks. Run
`python scripts/scan_secrets.py` to verify no credential literals exist here.

**This is not a lending product or credit decision engine.** Synthetic policy
content, filename/text document indicators instead of OCR, demo header identity,
SQLite, FastAPI background tasks. The 40% DTI threshold is illustrative only.
An automated recommendation never approves a loan; a human reviewer decides.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m scripts.seed_demo_data
uvicorn app.api.main:app --reload   # http://localhost:8000/docs
```

Demo identity headers (development only; replace with OIDC/JWT in production):

- `X-Tenant-ID: demo-bank`
- `X-User-ID: demo-reviewer`
- `X-Role: reviewer`

## RAG endpoints

```bash
# Ingest a policy document (chunked, checksummed, versioned, deduplicated)
curl -X POST http://localhost:8000/rag/documents \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer" \
  -d '{"document_id":"policy-v2","title":"Policy v2","text":"Debt to income above 40 percent needs human review."}'

# Query: hybrid BM25 + vector retrieval, tenant/role filter before ranking,
# cited extractive answer, validated semantic cache
curl -X POST http://localhost:8000/rag/query \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer" \
  -d '{"question":"debt to income review threshold"}'

curl http://localhost:8000/rag/evals -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer"
```

Retrieved text is untrusted data: chunks containing instruction-like text
(prompt injection) are excluded from answers and counted in the response.
Ingesting a new document version invalidates the answer cache, and cache keys
include tenant, role, and corpus version, so answers never leak across tenants.

## Loan workflow

```bash
curl -X POST http://localhost:8000/workflows \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" \
  -H "X-Role: reviewer" -H "Idempotency-Key: demo-001" \
  -d '{"application_id":"loan-001","applicant_name":"Taylor Example",
       "monthly_income":8000,"monthly_obligations":1800,
       "requested_loan_amount":20000,
       "documents":["identity.pdf","income-paystub.pdf"],
       "document_text":"identity verified; recent income paystub"}'
```

Then `GET /workflows/{id}`, `GET /workflows/{id}/audit`,
`POST /workflows/{id}/resume` with `{"decision":"approve","reason":"..."}`.

## Architecture

- **Domain:** Pydantic request, evidence, finding, result models (`extra="forbid"`).
- **Agents:** document, policy (RAG-backed), risk (deterministic DTI),
  compliance, decision — separate responsibilities, human approval required.
- **RAG (`app/rag/service.py`):** paragraph chunking with overlap, checksum
  versioning + dedupe, BM25 + hashing-vector hybrid retrieval, authorization
  filter before ranking, injection-chunk exclusion, cited extractive answers,
  tenant/role/version-validated cache, golden-set recall eval with a gate.
- **Persistence:** SQLAlchemy workflows, audit records, transactional outbox;
  idempotency keys with payload-hash conflict detection (409).
- **Baseline kept:** `app/infrastructure/policy_retriever.py` is the original
  lexical retriever from the upload, retained for comparison.

## Tests

```bash
pip install -e ".[dev]"
pytest -q
python scripts/scan_secrets.py
```

## Deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): Docker, Compose, Kubernetes,
Helm canary, rollback, and the production upgrade path (OIDC, Postgres,
durable workers, real embeddings/vector DB behind the same interfaces, OCR/PII
pipeline, observability, legal review).

## API summary

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/health/live`, `/health/ready` | Liveness / readiness |
| POST | `/rag/documents` | Ingest policy document |
| POST | `/rag/query` | Cited RAG answer |
| GET | `/rag/evals` | Golden-set recall + gate |
| POST | `/workflows` | Submit loan application |
| GET | `/workflows/{id}` | Workflow + result |
| POST | `/workflows/{id}/resume` | Human review decision |
| GET | `/workflows/{id}/audit` | Audit events |
| GET | `/admin/outbox` | Outbox inspection (administrator) |
