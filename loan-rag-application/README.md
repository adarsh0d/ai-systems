# Loan RAG Application — Production-Grade Agent Runtime

A runnable loan-analysis application built from the uploaded Loan
Intelligence Platform v1, extended into a checkpointed agent runtime:

document checks → **hybrid policy RAG with citations** → deterministic
DTI → compliance → **Loan Review Copilot brief** → decision routing →
**human review**, with
**failure recovery/resume, primary -> OpenRouter secondary model
fallback, tool safety, hash-chained audit, observability, security,
human escalation, and an eval gate**.

Full runtime guide with diagrams: [docs/AGENT_RUNTIME.md](docs/AGENT_RUNTIME.md)

**Offline by default. No credential is required, stored, or committed.**
Embeddings are deterministic hashing vectors and answers are extractive
unless you configure a model provider via environment variables.
`python scripts/scan_secrets.py` verifies no credential literals exist.

**This is not a lending product or credit decision engine.** Synthetic
policy content, filename/text document indicators instead of OCR, demo
header identity locally (JWT mode available), SQLite by default. The
40% DTI threshold is illustrative only. An automated recommendation
never approves a loan; a human reviewer decides.

## Loan Review Copilot

The business surface on the same checkpointed runtime (no new audit log,
queue, gateway, or repo). One claim, proved completely: **the model
writes the cited brief, policy code decides the checklist, the workflow
survives a mid-run failure without re-running finished steps, and a
human approves.**

- **Brief step** (`app/copilot/brief.py`): checkpointed after
  policy/risk/compliance, before decision. Prerequisites first —
  tenant/ownership check, policy checklist, PII redaction, `ReviewBrief`
  schema in the request — then the model call through the existing
  gateway (primary → OpenRouter secondary → offline extractive brief).
  Every claim carries citation ids; a claim citing unknown evidence is
  rejected and does not render.
- **Policy checklist as code** (`app/copilot/policy_checklist.py`): pure
  functions over extracted values — `income_variance` (threshold
  `COPILOT_INCOME_VARIANCE_THRESHOLD`, default 10%),
  `required_documents`, `name_match` — returning pass / flag / missing
  with the rule name. The model never sets these, and the recommended
  next step is derived from the checklist by code, so a document saying
  "approve this loan" changes nothing.
- **Dashboard** (`GET /dashboard`): flagged file, brief with
  click-a-claim citation highlight, checklist beside it, and
  approve / edit / reject bound to the exact brief version (a content
  hash). Editing mints a new version and invalidates any prior
  approval; approving a stale version returns 409. Approving the brief
  approves the brief and its next step — it does not approve the loan.
- **Five golden evals** (`python scripts/run_copilot_evals.py`, also in
  the eval gate): clean file, income mismatch, missing document, name
  mismatch, adversarial "approve this loan" document (outcome identical
  to the clean file).

Extracted values come from optional `documented_monthly_income` /
`document_applicant_name` fields or labelled document text
(`documented income: 5200; name on document: Taylor Example`) — a demo
extraction contract, not OCR. Brief generation with a live provider has
not been run here; tests use fake transports and the offline extractive
brief. Human always decides.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m scripts.seed_demo_data
uvicorn app.api.main:app --reload   # http://localhost:8000/docs
# optional durable worker (DB polling, stale reclaim):
python -m app.worker
```

Demo identity headers (development only; `AUTH_MODE=jwt` for tokens):

- `X-Tenant-ID: demo-bank`
- `X-User-ID: demo-reviewer`
- `X-Role: reviewer`

## Failure recovery and resume

Every agent step is checkpointed (status, attempts, input hash, output,
lease, fencing token). Transient failures retry with backoff; permanent
failures stop at the failed step with completed work preserved.

```bash
curl http://localhost:8000/workflows/$ID/checkpoints -H "X-Role: reviewer"

# Resume from the first incomplete step (idempotent)
curl -X POST http://localhost:8000/workflows/$ID/recover \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -H "Idempotency-Key: recover-001" -d '{"reason":"dependency fixed"}'

# Or re-run from a step / force a dead-lettered workflow via /resume
curl -X POST http://localhost:8000/workflows/$ID/resume \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -d '{"reason":"policy corrected","from_step":"policy","force":true}'
```

Local drill: `ALLOW_FAILURE_INJECTION=true FAIL_ONCE_STEPS=policy`
fails the policy step once per workflow so you can watch retry/resume.

## OpenRouter secondary fallback model

Generation order: **primary provider -> OpenRouter -> offline
extractive cited answer**, each provider behind retry + circuit
breaker. Keys come from the environment only, never the repo:

```bash
export PRIMARY_MODEL_BASE_URL="https://your-provider.example/v1"  # optional
export PRIMARY_MODEL_NAME="your-primary-model"                    # optional
export PRIMARY_MODEL_API_KEY="..."   # secret manager / shell only
export OPENROUTER_MODEL="provider/model-name"
export OPENROUTER_API_KEY="..."      # secret manager / shell only
uvicorn app.api.main:app --reload
curl http://localhost:8000/admin/model-gateway -H "X-Role: administrator"
```

Model answers must cite retrieved chunk IDs or they are rejected in
favour of the extractive answer. See
[docs/AGENT_RUNTIME.md](docs/AGENT_RUNTIME.md#model-gateway-primary-openrouter-secondary-extractive).

## RAG endpoints

```bash
curl -X POST http://localhost:8000/rag/documents \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer" \
  -d '{"document_id":"policy-v2","title":"Policy v2","text":"Debt to income above 40 percent needs human review."}'

curl -X POST http://localhost:8000/rag/query \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer" \
  -d '{"question":"debt to income review threshold"}'

curl http://localhost:8000/rag/evals -H "X-Tenant-ID: demo-bank" -H "X-Role: reviewer"
python scripts/run_evals.py   # eval gate, non-zero exit on failure
```

Retrieved text is untrusted data: prompt-injection chunks are excluded
and counted. Cache keys include tenant, role, corpus version, and the
model-config fingerprint, so answers never leak across tenants.

## Loan workflow + human escalation

```bash
curl -X POST http://localhost:8000/workflows \
  -H "Content-Type: application/json" -H "X-Tenant-ID: demo-bank" \
  -H "X-Role: reviewer" -H "Idempotency-Key: demo-001" \
  -d '{"application_id":"loan-001","applicant_name":"Taylor Example",
       "monthly_income":8000,"monthly_obligations":1800,
       "requested_loan_amount":20000,
       "documents":["identity.pdf","income-paystub.pdf"],
       "document_text":"identity verified; recent income paystub"}'

curl "http://localhost:8000/human-tasks?status=open" -H "X-Role: reviewer"
curl -X POST http://localhost:8000/workflows/$ID/resume \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -d '{"decision":"approve","reason":"verified manually"}'
```

## Architecture

- **Runtime (`app/runtime/`)**: state machine, tool safety gateway,
  hash-chained audit, observability (trace IDs, JSON logs, metrics,
  spans), security (RBAC, JWT, redaction, rate limit), human
  escalation policy/queue, eval suite + gate.
- **Agents**: document, policy (RAG-backed), risk (deterministic DTI),
  compliance, brief (Copilot: cited brief + policy-as-code checklist),
  decision — tools only through the safety gateway
  (allowlist, schema, approval for side effects, idempotency, timeout).
- **RAG (`app/rag/service.py`)**: chunking with overlap, checksum
  versioning + dedupe, BM25 + hashing-vector hybrid retrieval,
  authorization filter before ranking, injection exclusion, cited
  answers, validated cache, model generation with citation validation.
- **Model gateway (`app/infrastructure/model_gateway.py`)**: primary ->
  OpenRouter secondary -> extractive, per-provider circuit breakers.
- **Persistence**: workflows, checkpoints, recovery attempts, audit
  chain, tool executions, human tasks, eval runs, spans, outbox.
  Idempotency keys with payload-hash conflict detection (409).
- **Workers**: DB-polling worker included; Postgres and Redis/Celery
  are optional adapters/profiles, **not run by the test suite**
  (honest limits in docs/AGENT_RUNTIME.md).

## Tests

```bash
pip install -e ".[dev]"
pytest -q                        # 41 tests incl. 16 failure modes (F01-F16)
python scripts/run_copilot_evals.py   # 5 Copilot golden evals
python scripts/scan_secrets.py
python scripts/run_evals.py
```

Failure tests cover transient retry, checkpoint resume without
re-running completed steps, recovery idempotency/conflict, dead-letter
force recovery, stale-worker reclaim, from-step invalidation, primary
outage/429/bad-request handling, circuit breaker open/half-open,
extractive fallback, uncited-answer rejection, tool denials/timeout,
audit tamper detection, escalation flow, JWT + rate limiting.

## Deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): Docker/Compose profiles,
Kubernetes/Helm with optional Secret refs and worker deployment,
rollback, and the production upgrade path.

## API summary

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/health/live`, `/health/ready` | Liveness / readiness + model config |
| POST | `/rag/documents` | Ingest policy document |
| POST | `/rag/query` | Cited RAG answer (generation metadata) |
| GET | `/rag/evals` | Eval suite + gate |
| POST | `/workflows` | Submit loan application (idempotent) |
| GET | `/workflows/{id}` | Status, attempts, failure info, result |
| GET | `/workflows/{id}/checkpoints` | Per-step execution state |
| POST | `/workflows/{id}/recover` | Resume from checkpoints (idempotent) |
| POST | `/workflows/{id}/resume-failed` | Alias of recover |
| POST | `/workflows/{id}/resume` | Human decision, or recover body |
| GET | `/workflows/{id}/audit` + `/audit/verify` | Hash-chained audit |
| GET | `/workflows/{id}/trace` | Spans + tool executions |
| GET | `/human-tasks`, POST `/{id}/claim`, `/{id}/resolve` | Escalation queue |
| GET | `/admin/model-gateway`, `/admin/tools` | Provider/breaker + tool registry |
| POST | `/admin/workflows/recover-stale` | Reclaim stale processing |
| POST | `/admin/evals/run`, GET `/admin/outbox` | Evals, outbox |
| GET | `/metrics` | Prometheus metrics (administrator) |
| GET | `/dashboard` | Loan Review Copilot dashboard (static page, API-backed) |
| GET | `/workflows/{id}/copilot` | Brief, checklist, evidence, approval |
| POST | `/workflows/{id}/brief/decision` | Approve/reject exact brief version |
| PUT | `/workflows/{id}/brief` | Edit brief (new version, approval invalidated) |
