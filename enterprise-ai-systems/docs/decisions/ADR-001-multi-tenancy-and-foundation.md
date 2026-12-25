# ADR-001: Shared-schema multi-tenancy and Day 1 foundation choices

Status: Accepted (Day 1) · Decider: Adarsh (review pending)

## Context

The platform serves multiple enterprise tenants across invoice/reconciliation,
support/order, and loan/document-verification workflows. Tenant data (invoices,
loan documents) is financially sensitive; cross-tenant leakage is the
highest-severity failure class. Day 1 must establish isolation that later
days inherit, within a ~$100/month budget and a runnable-every-day constraint.

## Decision

1. **Shared database, shared schema, `tenant_id` column** on every
   tenant-owned table. Tenant identity is taken only from the verified
   session token; client-supplied tenant identifiers are rejected (422).
2. **Cross-tenant access returns 404**, indistinguishable from missing.
3. **RBAC** with three roles (admin/operator/viewer) enforced per route.
4. **HMAC-signed session tokens** (sub, tenant_id, role, iat, exp) and PBKDF2
   password hashing for Day 1; OIDC boundary on Day 2.
5. **Postgres + Redis** as the real stores (docker compose), with **labelled**
   SQLite and in-memory fallbacks for local/test runs. Active modes are
   reported in `/health`; fallbacks are never named as the real system.
6. **No LLM on Day 1.** The gateway placeholder returns 501
   `llm_not_configured`. Deterministic foundation before model behaviour.
7. **Append-only audit log** in the same transaction as each mutation,
   admin-only and tenant-scoped, event-shaped for a future Kafka outbox.

## Alternatives considered

- *Schema-per-tenant*: stronger blast-radius isolation, but migrations and
  connection management multiply per tenant; unjustified at current scale.
- *Database-per-tenant*: strongest isolation and residency story, highest
  operational cost; revisit if a tenant contractually requires it.
- *403 for cross-tenant*: leaks resource existence; rejected for financial data.
- *JWT library / full OIDC on Day 1*: correct end-state, wrong Day 1 scope;
  the claims model is kept OIDC-shaped to make Day 2 a swap, not a rewrite.
- *Row-level security in Postgres now*: valuable defence-in-depth, but it
  cannot be exercised by the SQLite test path; scheduled with the first
  shared Postgres environment so it is tested, not decorative.

## Consequences

- Isolation correctness depends on every query filtering `tenant_id`. This is
  enforced by a single scoped-access helper for cases, tenant filters on
  list/audit queries, and tests that attack cross-tenant read/update/delete.
  A future lint/CI check for unscoped queries is recorded as debt.
- No token revocation/refresh until Day 2; short TTL (1h default) bounds risk.
- Fallback divergence risk (SQLite vs Postgres, in-memory vs Redis) is real
  and disclosed; compose is the reference environment.
- Demo seed users must be disabled before any non-local deployment.

## Review triggers

First external tenant, first shared environment, any data-residency
requirement, or tenant count where noisy-neighbour effects appear (Day 27).
