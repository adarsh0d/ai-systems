# Day 1 Architecture — Multi-Tenant Foundation

## Diagram

```mermaid
flowchart LR
    subgraph Client
        UI["Next.js dashboard<br/>(TypeScript)"]
    end
    subgraph Platform["API gateway (FastAPI)"]
        RID["Request-id middleware"]
        AUTH["Auth: HMAC session token<br/>sub + tenant_id + role"]
        RBAC["RBAC guard<br/>admin / operator / viewer"]
        CASES["Cases service<br/>tenant-scoped queries"]
        AUDIT["Audit writer"]
        LLM["LLM gateway placeholder<br/>501 not_configured"]
    end
    subgraph Data
        DB[("PostgreSQL<br/>SQLite fallback, labelled")]
        CACHE[("Redis cache<br/>in-memory fallback, labelled")]
    end
    UI -->|HTTPS JSON + Bearer token| RID --> AUTH --> RBAC --> CASES
    CASES --> DB
    CASES --> CACHE
    CASES --> AUDIT --> DB
    RBAC --> LLM
```

## Component responsibilities

| Component | Responsibility | Explicitly not responsible for (yet) |
|---|---|---|
| Next.js dashboard | Login, health display, tenant case list/create | Business rules; it renders API truth, including fallback labels |
| Request-id middleware | Accept or mint `x-request-id`, echo it, embed in errors/audit | Tracing (OpenTelemetry arrives Day 7) |
| Auth | Verify HMAC token, extract principal (user, tenant, role) | Identity proofing/OIDC (Day 2), revocation |
| RBAC guard | Role check per route | Fine-grained per-resource ACLs |
| Cases service | Tenant-scoped CRUD, validation, cache invalidation | Workflow-specific logic (Days 4+) |
| Audit writer | Append-only record of logins and mutations | SIEM export, tamper-evidence |
| LLM gateway | Honest placeholder: status + 501 | Any model call (Day 22 gateway; first model use Day 4) |
| Cache | 30s case-list cache, prefix invalidation on write | Sessions, rate limiting |

## Data flow (create case)

1. Dashboard sends `POST /cases` with bearer token; body has no tenant field.
2. Middleware assigns/echoes `x-request-id`.
3. Auth verifies HMAC signature + expiry → principal `(user, tenant, role)`.
4. RBAC requires `admin|operator` (viewer gets structured 403).
5. Pydantic validates body; unknown fields (including `tenant_id`) → 422.
6. Case row written with `tenant_id` from the principal; audit row written in
   the same transaction; tenant case-list cache prefix invalidated.
7. Response is the case; cross-tenant reads of its id return 404.

## API contracts

Base: `http://localhost:8000`. All errors:
`{"error": {"code", "message", "request_id", "details"}}`.

| Method | Path | Auth | Success | Notes |
|---|---|---|---|---|
| GET | `/health` | none | 200 | Reports DB kind, cache mode, LLM status honestly |
| GET | `/health/ready` | none | 200 | DB `SELECT 1` |
| POST | `/auth/login` | none | 200 `{access_token, user}` | 401 `invalid_credentials` |
| GET | `/auth/me` | bearer | 200 | Session user + tenant |
| POST | `/cases` | admin, operator | 201 case | `tenant_id` in body → 422 |
| GET | `/cases?workflow=&status=&limit=` | any role | 200 `{items, cache}` | Own tenant only |
| GET | `/cases/{id}` | any role | 200 case | Cross-tenant → 404 |
| PATCH | `/cases/{id}` | admin, operator | 200 case | Partial update |
| DELETE | `/cases/{id}` | admin | 204 | Cross-tenant → 404 |
| GET | `/audit?limit=` | admin | 200 `{items}` | Own tenant only |
| GET | `/llm/status` | bearer | 200 | `not_configured` |
| POST | `/llm/chat` | bearer | **501** `llm_not_configured` | No faked output |

Case fields: `id, tenant_id, title, workflow`
(`invoice|reconciliation|support_order|loan_verification`), `status`
(`open|in_progress|resolved|closed`), `priority`
(`low|medium|high|critical`), `description, created_by, created_at, updated_at`.

## Database schema

```mermaid
erDiagram
    TENANTS ||--o{ USERS : has
    TENANTS ||--o{ CASES : owns
    TENANTS ||--o{ AUDIT_LOGS : scopes
    TENANTS { string id PK; string name; datetime created_at }
    USERS { string id PK; string tenant_id FK; string email; string password_hash; string role }
    CASES { string id PK; string tenant_id FK; string title; string workflow; string status; string priority; text description; string created_by }
    AUDIT_LOGS { string id PK; string tenant_id; string actor_id; string action; string resource_type; string resource_id; string request_id }
```

Indexes: `users.tenant_id`, `users.email`, `cases.tenant_id/workflow/status`,
`audit_logs.tenant_id/action`. Every tenant-owned query filters on
`tenant_id`; there is no code path that reads cases or audit rows unscoped.

## Events

Day 1 emits no external events. Audit rows are the event record
(`auth.login`, `case.create`, `case.update`, `case.delete`), each carrying
`tenant_id, actor_id, resource, request_id`. The Kafka backbone (Day 24)
will publish from this same shape via an outbox; the audit table is
deliberately event-shaped to make that migration mechanical.

## Sequence — cross-tenant access attempt

```mermaid
sequenceDiagram
    participant G as Globex admin
    participant API as API gateway
    participant DB as Database
    G->>API: GET /cases/{acme-case-id} (Globex token)
    API->>API: verify token → tenant=tenant-globex
    API->>DB: SELECT case WHERE id=? AND tenant_id='tenant-globex'
    DB-->>API: no row
    API-->>G: 404 not_found (same as missing; existence not leaked)
```
