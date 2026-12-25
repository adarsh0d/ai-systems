# Enterprise AI Operations Platform

One connected platform for three enterprise workflows — invoice processing and
reconciliation, support/order operations, and loan/document verification —
built over 30 days. Deterministic software handles deterministic rules; LLMs
are used only where they add measurable value.

**Status: multi-tenant foundation + Loan Document Checker AI.** Identity,
RBAC, tenant isolation and audit underneath; the first AI workflow on top
checks a loan pack (payslip, ID, bank statement): ingestion stores and
dedupes, extraction reads ingested text (OpenAI-compatible model when
`LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL` are set, otherwise a clearly
labelled offline demo extractor), deterministic code cross-checks name and
income, and flags route to a human review queue. The model never approves. Full plan: [`docs/MASTER-PLAN.md`](docs/MASTER-PLAN.md) ·
Day 1 detail: [`docs/day-01-plan.md`](docs/day-01-plan.md) ·
Architecture: [`docs/architecture/day-01-architecture.md`](docs/architecture/day-01-architecture.md) ·
Decision record: [`docs/decisions/ADR-001-multi-tenancy-and-foundation.md`](docs/decisions/ADR-001-multi-tenancy-and-foundation.md)

## What works today

- Login with HMAC-signed session tokens carrying user, tenant, and role
  (PBKDF2 password hashing; tokens are not JWTs and are not called JWTs)
- RBAC: `viewer` read-only, `operator` create/update, `admin` also delete
  and read the audit log
- Tenant-scoped cases CRUD. `tenant_id` comes from the session only;
  client-supplied tenant ids are rejected (422), cross-tenant access is 404
- Append-only audit log (logins, case mutations), admin-only, tenant-scoped
- Structured errors with `request_id` on every response
- Health endpoints that report database/cache/LLM modes honestly
- Next.js + TypeScript dashboard: health, login, tenant cases, loan checker
- Loan Document Checker: `POST /loan/applications`,
  `.../documents` (ingestion: checksum + dedupe, no model call),
  `.../check` (PII redaction -> extraction -> Pydantic schema gate ->
  deterministic name/income/missing-document flags), `GET /loan/review-queue`,
  human decision endpoint; golden evals in `backend/evals/`

## Run it

### Option A — Docker Compose (Postgres + Redis, the reference environment)

```bash
docker compose up --build
# dashboard http://localhost:3000 · API http://localhost:8000/health
```

### Option B — Local, zero infrastructure (labelled fallbacks)

```bash
# backend (SQLite fallback + in-memory cache fallback, both labelled in /health)
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000

# frontend, in a second terminal
cd frontend
npm install
npm run dev   # http://localhost:3000
```

Configuration via environment (see `.env.example`): `DATABASE_URL`
(Postgres or SQLite), `REDIS_URL` (optional), `AUTH_SECRET`,
`TOKEN_TTL_SECONDS`, `CORS_ORIGINS`, `NEXT_PUBLIC_API_URL`.

### Demo users (local only — disable before any non-local deployment)

| Email | Password | Tenant | Role |
|---|---|---|---|
| admin@acme.example | admin123 | tenant-acme | admin |
| operator@acme.example | operator123 | tenant-acme | operator |
| viewer@acme.example | viewer123 | tenant-acme | viewer |
| admin@globex.example | admin123 | tenant-globex | admin |
| operator@globex.example | operator123 | tenant-globex | operator |

Try the isolation guarantee: create a case as Acme, then log in as Globex —
the case does not exist there (404, so existence does not leak).

## Tests

```bash
cd backend && .venv/bin/python -m pytest tests -q   # 39 tests
cd backend && .venv/bin/python -m evals.loan_checker_evals   # 5/5 golden evals
cd frontend && npm run typecheck && npm run build
```

Tests cover auth, tampered tokens, RBAC, cross-tenant isolation
(read/update/delete/list), validation, audit scoping, health honesty, and
the LLM placeholder.

## Repository layout

```
docs/            master plan, day plans, architecture, decisions, benchmarks, runbooks
backend/         FastAPI API gateway (Day 1 vertical slice) + tests
frontend/        Next.js TypeScript dashboard
platform/        api-gateway, llm-gateway, inference, workflow-engine, integration-hub, observability
data/            ingestion, synchronization, indexing, retrieval
applications/    invoice-processing, reconciliation, loan-processing, support-operations
infrastructure/  docker, kubernetes, helm, terraform
tests/           integration, security, performance, chaos
videos/          per-day video plans/assets
```

Directories without code yet contain a README stating which day fills them.

## Honest limitations

- No LLM key is configured locally; loan extraction then uses the labelled
  offline demo extractor (regex over document text), and `/llm/chat` still
  returns 501. Documents are ingested as text; PDF/OCR ingestion is not
  built yet.
- Local verification used the labelled SQLite + in-memory fallbacks.
  Postgres/Redis are wired in docker compose but were not run in the build
  environment (no Docker available there) — compose is the reference path
  and still needs its first run.
- Auth is demo-grade: seeded users with documented passwords, HMAC tokens
  with no refresh/revocation, token stored in `localStorage` by the
  dashboard. OIDC boundary and hardening are Day 2.
- Schema is created with `create_all`, not migrations (Alembic before the
  first shared environment).
- No load, security-audit, or chaos results exist yet; no performance or
  accuracy metrics are claimed anywhere in this repo.
- Cloud/model spend so far: **$0** against a ~$100/month ceiling.
