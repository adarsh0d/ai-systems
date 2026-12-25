# Day 1 — Multi-Tenant Architecture Foundation

## A. Business problem

Every enterprise AI workflow in this platform — invoice/reconciliation,
support/order, loan/document verification — serves multiple customer
organisations (tenants) whose data must never mix. A cross-tenant leak in
invoice or loan data is not a bug, it is a company-ending event. So Day 1 is
not a model demo; it is the foundation every later day stands on: identity,
tenant isolation, role-based access, audit, and a runnable vertical slice
that proves the boundaries hold. Deterministic first, LLM second — there is
deliberately no model today.

## B. Requirements

Functional:
- Login with seeded demo users across two tenants; session token carries
  user, tenant, and role.
- RBAC: `viewer` read-only, `operator` create/update, `admin` also delete
  and read the audit log.
- Cases (generic unit of operational work) CRUD, always tenant-scoped.
- Audit log of logins and case mutations, admin-only, tenant-scoped.
- Health endpoints reporting database/cache/LLM modes honestly.
- LLM gateway placeholder that returns 501 instead of faking output.

Non-functional:
- `tenant_id` comes from the verified session only — never from client input.
- Cross-tenant access returns 404 (existence does not leak), not 403.
- Structured errors with `request_id` on every response.
- Pydantic validation on every input; unknown fields rejected.
- Postgres + Redis via docker compose; SQLite + in-memory fallbacks for
  zero-dependency local runs, labelled as fallbacks wherever reported.
- Runs within the ~$100/month budget: Day 1 spend is $0 (all local).

Non-goals (explicit): no LLM calls, no document ingestion, no OIDC, no
migrations framework, no Kubernetes yet. Each has a scheduled day.

## C. Architecture

See `docs/architecture/day-01-architecture.md` for the diagram, component
responsibilities, data flow, API contracts, schema, events, and sequence.
In one line: Next.js dashboard → FastAPI API gateway (auth, RBAC, tenant
scoping, audit) → Postgres/SQLite, with Redis/in-memory cache and an honest
LLM-gateway placeholder beside it.

## D. Implementation

- `backend/` — FastAPI + Pydantic + SQLAlchemy. PBKDF2 password hashing,
  HMAC-SHA256 session tokens (not JWTs, and not called JWTs), request-id
  middleware, structured error envelope, tenant-scoped queries everywhere.
- `frontend/` — Next.js + TypeScript dashboard: health badges (including
  fallback labels), login, tenant case list/create.
- `docker-compose.yml` — Postgres 16, Redis 7, backend, frontend with
  healthchecks.
- Demo tenants `tenant-acme` / `tenant-globex`; demo users in README.

## E. Staff-level trade-offs

- **Shared schema + `tenant_id` column** vs schema-per-tenant vs
  database-per-tenant: shared schema is the only choice that keeps Day 1
  simple and migrations sane at small tenant counts; isolation is enforced
  in the query layer and proven by tests. Revisit if a tenant needs
  contractual data residency (ADR-001).
- **404 over 403 for cross-tenant ids**: 403 confirms the resource exists.
  For financial documents, existence itself is sensitive.
- **HMAC tokens over JWT library / OIDC on Day 1**: fewer moving parts, and
  the claims model (sub, tenant, role, exp) is exactly what OIDC will fill
  on Day 2. The cost: no revocation or refresh yet — recorded as debt.
- **Rejecting client-supplied `tenant_id` with 422** (`extra="forbid"`)
  instead of silently ignoring it: silent ignoring hides client bugs and
  spoof attempts; rejection surfaces both.
- **SQLite/in-memory fallbacks, labelled**: a foundation that only runs with
  full infra slows every later day. The risk is fallback behaviour diverging
  from Postgres/Redis — mitigated by reporting the active mode in `/health`
  and never calling a fallback by the real system's name.
- **No model on Day 1**: an LLM demo without tenant isolation would be
  building the roof first. The 501 placeholder makes the absence explicit
  and testable.

## F. Testing

`backend/tests/test_api.py` — pytest + FastAPI TestClient against an isolated
SQLite database. Covers health honesty (fallback labels), request-id echo,
login success/failure, tampered token, RBAC (viewer read-only, operator
cannot delete, admin can), cross-tenant 404 on read/update/delete, list
isolation, client-supplied `tenant_id` rejection, structured 422s, audit
admin-only + tenant-scoped, and the LLM 501. Run: `cd backend &&
.venv/bin/python -m pytest tests -q`. Not covered yet: Postgres/Redis
integration (needs Docker), load, browser E2E — scheduled, not skipped
silently.

## G. Acceptance criteria (measurable, checked)

- [x] Two tenants seeded; a case created in Acme is invisible and
      unmodifiable from Globex (404) — test-proven.
- [x] Viewer cannot create (403); operator cannot delete (403) or read
      audit (403); admin can do both — test-proven.
- [x] Client-supplied `tenant_id` rejected with 422 — test-proven.
- [x] Every error is structured with code, message, and request_id.
- [x] `/health` reports `sqlite-fallback` / `in-memory-fallback` /
      `llm not_configured` truthfully in local mode.
- [x] `/llm/chat` returns 501 `llm_not_configured`; no faked model output.
- [x] Full test suite passes (exact count in README / delivery report).
- [x] Frontend builds (Next.js production build) or the blocker is reported.
- [x] Spend: $0. Nothing published or pushed.

## H. GitHub deliverables

Runnable code (`backend/`, `frontend/`), root README with run instructions
and honest limitations, architecture doc with Mermaid diagram, ADR-001,
master plan, this Day 1 plan, docker compose, tests. Benchmarks: none yet,
and none claimed. Repository is local only until reviewed.

## I. Video / LinkedIn plan (not produced yet)

60–90s beats: (1) Hook — "Day 1 of building an enterprise AI platform, and
I'm not calling a model." (2) The risk: two tenants, one leaked invoice ends
the company. (3) Demo: login as Acme, create a case; login as Globex, the
case does not exist — 404, not 403, and why. (4) RBAC + audit in one shot.
(5) The honest 501 from the LLM gateway. (6) Close: foundation first,
invoice extraction tomorrow. LinkedIn: detailed post, CAPS headings, no
video-first framing, trade-offs (shared schema, 404-vs-403) as the substance
for a recruiter/staff-engineer audience. Script to be checked against the
settled video checklist before any recording.
