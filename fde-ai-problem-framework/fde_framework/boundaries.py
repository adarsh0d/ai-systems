"""Step 03 — Establish boundaries.

Identity comes from a verified session, never from a client-supplied id.
Every record is tenant-scoped: another tenant's record answers 404 (not
403), so even its existence does not leak. Roles are checked on every
route. PII is redacted before any text reaches a model or a log line.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from enum import Enum


class Role(Enum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"


ROLE_RANK = {Role.VIEWER: 1, Role.OPERATOR: 2, Role.ADMIN: 3}


class BoundaryError(Exception):
    status = 403


class NotFound(BoundaryError):
    status = 404


class Forbidden(BoundaryError):
    status = 403


class Unauthenticated(BoundaryError):
    status = 401


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    role: Role

    def require(self, minimum: Role) -> None:
        if ROLE_RANK[self.role] < ROLE_RANK[minimum]:
            raise Forbidden(f"role {self.role.value} cannot do this; needs {minimum.value}")


# --- Signed session tokens (demo HMAC; swap for OIDC in production) --------

def issue_token(principal: Principal, secret: str, ttl_seconds: int = 3600) -> str:
    payload = {
        "sub": principal.user_id,
        "tenant": principal.tenant_id,
        "role": principal.role.value,
        "exp": int(time.time()) + ttl_seconds,
    }
    body = json.dumps(payload, sort_keys=True).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body.hex() + "." + sig


def verify_token(token: str, secret: str) -> Principal:
    try:
        body_hex, sig = token.split(".", 1)
        body = bytes.fromhex(body_hex)
    except (ValueError, AttributeError):
        raise Unauthenticated("malformed token") from None
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise Unauthenticated("bad signature")
    payload = json.loads(body)
    if payload["exp"] < int(time.time()):
        raise Unauthenticated("token expired")
    return Principal(payload["sub"], payload["tenant"], Role(payload["role"]))


# --- Tenant-scoped store -----------------------------------------------------

class TenantStore:
    """In-memory records keyed by (tenant, id). Cross-tenant reads are 404."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], dict] = {}

    def put(self, principal: Principal, record_id: str, record: dict) -> dict:
        principal.require(Role.OPERATOR)
        stored = {**record, "tenant_id": principal.tenant_id, "id": record_id}
        self._records[(principal.tenant_id, record_id)] = stored
        return stored

    def get(self, principal: Principal, record_id: str) -> dict:
        record = self._records.get((principal.tenant_id, record_id))
        if record is None:
            raise NotFound("not found")  # same answer whether it exists elsewhere or not
        return record

    def list(self, principal: Principal) -> list[dict]:
        return [r for (tenant, _), r in self._records.items() if tenant == principal.tenant_id]

    def delete(self, principal: Principal, record_id: str) -> None:
        principal.require(Role.ADMIN)
        self.get(principal, record_id)
        del self._records[(principal.tenant_id, record_id)]


# --- PII redaction, applied before model calls and logging -------------------

_PATTERNS = [
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[EMAIL]"),
    (re.compile(r"\b(?:\+?\d[\s-]?){10,15}\d\b"), "[PHONE]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[CARD]"),
    (re.compile(r"\b(?:account|acct|a/c)\s*(?:no\.?|number)?\s*[:#]?\s*\d{6,}\b", re.I), "[ACCOUNT]"),
]


def redact_pii(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text
