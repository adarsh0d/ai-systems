# ADR-002: Identity only from the verified session; server-side revocation

Status: accepted (Day 2, 2026-12-25)

## Decision
- The principal (user, tenant, role) is read only from the verified
  session token. Request bodies, query params, and client headers never
  supply identity. Account-style endpoints take no customer ID at all.
- Each token carries a unique `jti`. Logout inserts the `jti` into
  `revoked_sessions`; `current_principal` checks it on every request.
- Role checks run per route (`require_roles`); denials are audited.

## Why
Client-supplied IDs are the classic IDOR. Stateless signed tokens cannot
be un-signed at logout, so revocation needs a server-side record keyed
by `jti`; the lookup is one indexed primary-key read per request.

## Trade-offs / debt
- Revocation check adds a DB read per request (cacheable in Redis later).
- HMAC demo tokens are not OIDC; production moves to a managed IdP,
  httpOnly cookies/BFF, refresh rotation, and revoked-row cleanup.
