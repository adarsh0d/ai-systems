"""Verified session identity.

Production shape: the customer identity comes from a *verified* session
token, never from a customer/order id the frontend puts in the body.
Here the demo issuer mints HMAC-SHA256 signed tokens for the seeded demo
customers (and one seeded staff approver) so the whole verification path
-- signature, expiry, role, subject -- runs for real offline. In
production the issuer is replaced by the real identity provider / login
service; `verify_token` and everything downstream stay the same.

Legacy demo fallback: the old `X-Customer-Id` header / body `customer_id`
still work when no token is sent, so the existing demo frontend and
tests keep running. That fallback is NOT authentication. Set
REQUIRE_VERIFIED_SESSION=1 to disable it: customer endpoints then
require a verified customer token and staff endpoints a staff token.
Whenever a token *is* sent it is authoritative -- a body/header claim
that disagrees with the token subject is rejected, not merged.
"""
import base64
import hashlib
import hmac
import json
import os
import time
import uuid

# Seeded demo identities. Production: these come from the IdP directory.
SEEDED_CUSTOMERS = {
    "cust-adarsh", "cust-priya", "cust-elena", "cust-kenji",
    "cust-marcus", "cust-sofia",
}
SEEDED_STAFF = {"support-lead", "support-agent"}

_TOKEN_TTL_S = int(os.getenv("SESSION_TOKEN_TTL_SECONDS", "3600"))


def _secret() -> bytes:
    # Demo default so the flow runs offline; production must set a real
    # secret (or, better, verify IdP-issued JWTs against its JWKS).
    return os.getenv("SESSION_SIGNING_SECRET",
                     "demo-only-signing-secret").encode()


def require_verified() -> bool:
    return os.getenv("REQUIRE_VERIFIED_SESSION", "").strip() in (
        "1", "true", "yes")


class AuthError(Exception):
    def __init__(self, detail: str, status: int = 401):
        super().__init__(detail)
        self.status = status


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(subject: str, role: str = "customer",
                ttl_s: int | None = None) -> dict:
    """Mint a signed session token for a seeded demo identity.

    This is the demo login. It refuses unknown subjects so a frontend
    cannot invent an identity; production replaces this with a real
    credential check at the IdP.
    """
    known = SEEDED_STAFF if role == "staff" else SEEDED_CUSTOMERS
    if role not in ("customer", "staff") or subject not in known:
        raise AuthError(f"unknown demo {role} identity", status=401)
    now = int(time.time())
    payload = {"sub": subject, "role": role, "iat": now,
               "exp": now + (ttl_s if ttl_s is not None else _TOKEN_TTL_S),
               "jti": uuid.uuid4().hex[:16]}
    body = _b64(json.dumps(payload, sort_keys=True).encode())
    sig = _b64(hmac.new(_secret(), body.encode(),
                        hashlib.sha256).digest())
    return {"access_token": f"{body}.{sig}", "token_type": "bearer",
            "subject": subject, "role": role,
            "expires_at": payload["exp"],
            "issuer": "demo-seeded-session (production: IdP login)"}


def verify_token(token: str) -> dict:
    """Verify signature + expiry. Returns claims or raises AuthError."""
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode(),
                                 hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise AuthError("invalid session token signature")
        claims = json.loads(_unb64(body))
    except AuthError:
        raise
    except Exception:
        raise AuthError("malformed session token")
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise AuthError("malformed session token")
    if int(claims.get("exp", 0)) <= int(time.time()):
        raise AuthError("session token expired")
    return claims


def bearer_claims(authorization: str | None) -> dict | None:
    """Claims from an Authorization header, or None if none was sent.
    A header that is present but invalid is an error, never ignored."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError("Authorization must be a Bearer session token")
    return verify_token(token.strip())
