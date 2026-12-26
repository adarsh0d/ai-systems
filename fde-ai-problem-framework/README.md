# FDE AI Problem Framework

How a Forward Deployed Engineer approaches an enterprise AI problem — as a
complete, runnable system. All 10 steps are implemented as code, wired into
a reference insurance-claim pipeline, exposed over FastAPI, covered by
tests, and deployable with Docker, Kubernetes or Helm.

## The 10 steps, as code

| # | Step | Module | What it does |
| --- | --- | --- | --- |
| 01 | Understand the business outcome | `fde_framework/outcome.py` | Owner, automated work, baseline → target metric, guardrail; `evaluate()` checks success in code |
| 02 | Decompose the problem | `fde_framework/decompose.py` | Every step classified LLM / deterministic / human; validation rejects LLM arithmetic and regex-for-free-text |
| 03 | Establish boundaries | `fde_framework/boundaries.py` | Signed session tokens, RBAC, tenant-scoped store (cross-tenant = 404), PII redaction before the model |
| 04 | Design the state machine | `fde_framework/state_machine.py` | Validated transitions, checkpoints, restore-after-crash, recovery paths |
| 05 | Engineer the AI layer | `fde_framework/ai_layer.py` | Versioned prompts, structured-output schema gate, tenant-scoped BM25 retrieval, model routing, context budget, real model call or labelled offline extractor |
| 06 | Control execution | `fde_framework/control.py` | Tool allow-list, argument schema, role checks, human approval bound to the exact payload hash |
| 07 | Engineer failures | `fde_framework/failures.py` | Retry + backoff, per-dependency timeout, circuit breaker, idempotency ledger, compensation, reconciliation |
| 08 | Measure quality | `fde_framework/evals.py` | Golden-dataset exact-flag evals; a judge scores quality but never overrides a deterministic failure |
| 09 | Make it observable | `fde_framework/observability.py` | Correlation-ID spans, structured logs, counters, model cost accounting |
| 10 | Close the improvement loop | `fde_framework/improvement.py` | Overrides → feedback → regression eval cases, version registry + regression gate, canary with rollback rule |

`fde_framework/checklist.py` holds the 10 steps as data: a design is not
ready to build until every step has its evidence.
`fde_framework/pipeline.py` wires everything into `ClaimPipeline`, the
reference system the API serves.

## Architecture

```mermaid
flowchart LR
    Client -->|Bearer session| API[FastAPI app.py]
    API --> B[03 Boundaries<br/>identity · tenant · RBAC · redaction]
    B --> SM[04 State machine<br/>checkpointed]
    SM --> AI[05 AI layer<br/>prompt v · schema gate · retrieval]
    AI --> R[Deterministic checks<br/>02 decomposition]
    R -->|flags| HR[Human review]
    R -->|clean| TG[06 Tool gateway<br/>allow-list · approval hash]
    TG --> PAY[Idempotent payment<br/>07 failures]
    API -.-> OBS[09 Observability<br/>spans · logs · cost]
    HR -.-> FB[10 Feedback → golden evals<br/>regression gate · canary]
    FB -.-> AI
```

Deterministic software for deterministic rules: the model extracts, code
decides, a human approves where risk demands it. Identity and tenant come
from the verified session — a client-supplied `tenant_id` is rejected
(422), and another tenant's case answers 404 so existence never leaks.

## Run it

```bash
# Pipeline demo — no dependencies, no API key
python examples/end_to_end.py
python examples/insurance_claim.py

# Tests
pip install -r requirements-dev.txt
python -m pytest tests -q

# API service
cp .env.example .env        # set SESSION_SECRET / DEMO_PASSWORD
uvicorn app:app --reload    # http://localhost:8000/docs

# Docker
docker compose up --build
```

Demo users: `operator@insurer-a`, `admin@insurer-a`, `viewer@insurer-a`,
`operator@insurer-b` with the `DEMO_PASSWORD` from `.env`. Set
`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` for a real OpenAI-compatible
model; without them a clearly labelled offline extractor runs the same
code path and `/health` says so.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Status + which extractor is active |
| `POST /auth/login` | Demo login → signed session token |
| `GET /framework` | Steps 1–2 as data: outcome, decomposition, checklist |
| `POST /claims` | Ingest + extract + check + route one claim |
| `GET /claims/{id}` | Tenant-scoped read (other tenant → 404) |
| `POST /claims/{id}/approve-payment` | Admin approval bound to exact payload |
| `POST /claims/{id}/pay` | Controlled, idempotent payment |
| `POST /claims/{id}/feedback` | Human override → improvement loop |
| `GET /evals` | Golden-dataset results |
| `GET /metrics` | Counters, spans, model cost |

## Deployment

Docker, compose, Kubernetes manifests, a Helm chart with a canary toggle,
the eval-gate → canary → promote/rollback release process, and a runbook:
see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Layout

```
fde_framework/   one module per step (table above) + pipeline.py
app.py           FastAPI service over ClaimPipeline
examples/        end_to_end.py (all 10 steps), insurance_claim.py (checklist)
tests/           step-by-step tests + API tests
docs/            DEPLOYMENT.md — docker/k8s/helm, canary, rollback, runbook
k8s/  helm/      manifests and chart
Dockerfile  docker-compose.yml  .env.example
```

## Honest limitations

Demo HMAC auth and in-memory stores (swap for OIDC + Postgres/Redis before
real traffic); state is process-local, so one replica until externalised;
the offline extractor is a labelled stand-in, not a model.
