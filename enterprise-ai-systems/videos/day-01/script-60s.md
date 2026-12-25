# Day 1 — The Tenant Wall (60-second reel script, for approval)

Status: **script only — not rendered, not published.** Recut of the Day 1
2:30 video to the new 60s rule; same built system, one sharp idea.
Title first screen: BUILD AN "ENTERPRISE AI PLATFORM" — Day 1: The Tenant Wall.
Voice 1, captions burned in, code typing proof, thumbnail unchanged template.

## Beats

- **0–3s Hook:** tenant-wall failure, title on screen.
- **3–13s Design:** Next.js → FastAPI → PostgreSQL diagram, session token highlighted.
- **13–48s Code/proof:** tenant-scoped query typed; Acme creates, Globex 404; spoofed `tenant_id` → 422; RBAC line over route-guard code.
- **48–57s Test:** test run, 20 passed, cross-tenant cases named.
- **57–60s Conclusion:** takeaway + code below + follow day two.

## Spoken script (130 words)

1. Two companies. One AI platform. If Globex can see Acme's invoice, you're done. One leak ends trust, contracts, and the company.
2. Day one is not the model. It's the tenant wall.
3. Next.js dashboard. FastAPI backend. PostgreSQL stores cases. Every query is scoped to the company in the verified session token, never an ID sent by the frontend.
4. Watch. Acme creates a case. Globex asks for it. Answer: 404, exactly like it never existed. Even existence doesn't leak.
5. Try to spoof it? Send your own tenant ID. Validation rejects unknown fields: 422, nothing saved.
6. Viewers read. Operators write. Only admins delete, or read the audit log.
7. Twenty tests pass: cross-tenant read, update, delete, spoofing, tampered tokens.
8. Identity, isolation, permissions, audit, before any model. That's enterprise AI. Code below. Follow day two.

## On-screen term labels (once each, after context)

Tenant isolation · session token · validation (Pydantic) · RBAC · audit log.

## LinkedIn angle (detail lives here, not in the reel)

Shared-schema multi-tenancy vs schema-per-tenant vs database-per-tenant:
cost, isolation strength, migration pain, noisy neighbours. Why 404 not 403
(existence leak). ADR-001 link, honest limitations (HMAC tokens, demo auth,
SQLite fallback labelled), code link.
