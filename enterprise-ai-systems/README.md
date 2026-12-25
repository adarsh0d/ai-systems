# Enterprise AI Operations Platform

One connected platform for three enterprise workflows — invoice processing and
reconciliation, support/order operations, and loan/document verification —
built over 30 days. Deterministic software handles deterministic rules; LLMs
are used only where they add measurable value.

**Day 1 status: multi-tenant architecture foundation.** Identity, RBAC,
tenant isolation, audit, and a runnable vertical slice. There is deliberately
no model yet: the LLM gateway returns `501 llm_not_configured` rather than
faking output. Full plan: [`docs/MASTER-PLAN.md`](docs/MASTER-PLAN.md) ·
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
- Next.js + TypeScript dashboard: health, login, tenant cases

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
cd backend && .venv/bin/python -m pytest tests -q   # 20 tests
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

## Honest limitations (Day 1)

- No LLM is configured; `/llm/chat` returns 501 by design.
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
