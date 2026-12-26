"""Security primitives: redaction, JWT verification, rate limiting, RBAC.

Honest scope: demo header identity is for local development. JWT mode
verifies HS256 tokens with an environment-provided secret (internal
service-to-service). Internet-facing production should verify OIDC
tokens against the provider JWKS at the API gateway and pass verified
claims inward. The rate limiter is in-process (per replica); a shared
Redis limiter is the documented production upgrade, not yet run here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time

from app.core.config import SecuritySettings

# Role -> permissions. Checked server-side on every protected route;
# the model's or client's claimed role is never trusted beyond auth.
PERMISSIONS: dict[str, set[str]] = {
    "administrator": {"*"},
    "reviewer": {
        "workflow:submit", "workflow:read", "workflow:review",
        "workflow:recover", "rag:ingest", "rag:query", "rag:evals",
        "human_task:read", "human_task:resolve", "audit:read",
    },
    "applicant": {"workflow:submit", "workflow:read", "rag:query"},
    "viewer": {"workflow:read", "rag:query"},
    # Internal agent identities, used by the tool gateway.
    "agent": {"tool:read"},
}


def has_permission(role: str, permission: str) -> bool:
    granted = PERMISSIONS.get(role, set())
    return "*" in granted or permission in granted


_PII_PATTERNS = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[redacted-email]"),
    (re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b"),
     "[redacted-phone]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[redacted-ssn]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[redacted-card]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._-]{12,}"), r"\1 [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[redacted-credential]"),
]

_SENSITIVE_KEYS = {"password", "secret", "token", "authorization", "api_key",
                   "apikey", "credential", "ssn", "card_number"}


def redact_text(text: str) -> str:
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def sanitize(value, *, max_str: int = 500):
    """Recursively redact PII/secrets and cap sizes for logs/audit/spans."""
    if isinstance(value, dict):
        return {
            key: ("[redacted]" if key.lower() in _SENSITIVE_KEYS
                  else sanitize(item, max_str=max_str))
            for key, item in list(value.items())[:50]
        }
    if isinstance(value, (list, tuple)):
        return [sanitize(item, max_str=max_str) for item in list(value)[:50]]
    if isinstance(value, str):
        return redact_text(value)[:max_str]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))[:max_str]


def canonical_hash(payload) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class AuthError(Exception):
    pass


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def verify_jwt(token: str, settings: SecuritySettings) -> dict:
    """Verify an HS256 JWT and return the principal. Secret from env only."""
    secret = os.getenv(settings.jwt_credential_env)
    if not secret:
        raise AuthError("JWT auth is not configured on the server.")
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthError("Malformed token.")
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(signature_b64)
    except Exception:
        raise AuthError("Malformed token.")
    if header.get("alg") != "HS256":
        raise AuthError("Unsupported token algorithm.")
    expected = hmac.new(
        secret.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(expected, signature):
        raise AuthError("Invalid token signature.")
    now = time.time()
    if payload.get("exp") is not None and now >= float(payload["exp"]):
        raise AuthError("Token expired.")
    if payload.get("nbf") is not None and now < float(payload["nbf"]):
        raise AuthError("Token not yet valid.")
    if settings.jwt_issuer and payload.get("iss") != settings.jwt_issuer:
        raise AuthError("Invalid token issuer.")
    if settings.jwt_audience:
        audiences = payload.get("aud")
        audiences = audiences if isinstance(audiences, list) else [audiences]
        if settings.jwt_audience not in audiences:
            raise AuthError("Invalid token audience.")
    tenant_id = payload.get("tenant_id")
    user_id = payload.get("sub")
    role = payload.get("role", "viewer")
    if not tenant_id or not user_id:
        raise AuthError("Token missing tenant_id/sub claims.")
    if role not in PERMISSIONS:
        raise AuthError("Token has an unknown role.")
    return {"tenant_id": str(tenant_id), "user_id": str(user_id), "role": role}


class RateLimiter:
    """In-process token bucket per key (tenant+route group).

    Per-replica only: with N replicas the effective limit is N x the
    configured value. Move buckets to Redis for a global limit.
    """

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.capacity = max(1, per_minute)
        self.refill_per_second = self.capacity / 60.0
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> tuple[bool, float]:
        now = self._clock()
        with self._lock:
            tokens, updated = self._buckets.get(key, (float(self.capacity), now))
            tokens = min(self.capacity, tokens + (now - updated) * self.refill_per_second)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0.0
            self._buckets[key] = (tokens, now)
            return False, (1.0 - tokens) / self.refill_per_second
