# Day 2 — Session-Guarded Account

Business problem: an attacker edits the customer ID in the browser and
opens someone else's account. If identity comes from the client, every
later AI workflow (support, loan, invoice) inherits that hole.

## What was built (on the Day 1 foundation)
- `GET /account` — the caller's own account, derived only from the
  verified session. There is deliberately no `customer_id` parameter;
  editing an ID in the URL changes nothing (tested).
- Unique `jti` per session token; `POST /auth/logout` records it in
  `revoked_sessions`; every request checks revocation, so a logged-out
  token is 401 immediately despite a valid signature and future expiry.
  Other sessions for the same user stay alive.
- Tampered claims (viewer rewriting role to admin) fail signature
  verification: 401. Expired tokens: 401.
- RBAC unchanged (viewer read, operator write, admin delete+audit);
  denied attempts now write an `auth.forbidden` audit record.
- Audit covers login, logout, forbidden attempts, and case writes,
  tenant-scoped, admin-only.

## Verification (real runs, 2026-12-25)
- 29 pytest passed (20 Day 1 + 9 Day 2 in `backend/tests/test_day2_session.py`).
- Live demo: edited customer_id -> own account 200; tampered role ->
  401 bad signature; viewer delete -> 403; logout -> 200; token reuse
  after logout -> 401 session revoked.

## Honest limitations / debt
- Demo auth is HMAC-signed tokens, not OIDC/a managed IdP (ADR-002).
- Bearer token in header; production browser flow should use httpOnly,
  Secure, SameSite cookies + CSRF defence, or a BFF session.
- No refresh-token rotation yet; revocation table needs expiry cleanup.
- No model call on Day 2 by design: identity is the prerequisite every
  later model/tool call sits behind.
