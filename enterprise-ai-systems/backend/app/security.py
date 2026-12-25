"""Password hashing (PBKDF2) and HMAC-signed session tokens.

Day 1 deliberately avoids a JWT dependency: the token is
base64url(json_payload) + "." + base64url(HMAC-SHA256(payload)).
It is NOT a JWT and must not be presented as one. A production system
would use OIDC / a managed IdP; see ADR-001.
"""

import base64
import hashlib
import hmac
import json
import os
import time
import uuid

from .config import settings

ROLES = ("admin", "operator", "viewer")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return f"pbkdf2_sha256$120000${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(user_id: str, tenant_id: str, role: str) -> str:
    now = int(time.time())
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "jti": str(uuid.uuid4()),  # unique session id, revocable on logout
        "iat": now,
        "exp": now + settings.token_ttl_seconds,
    }
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(settings.auth_secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64url(sig)}"


class TokenError(Exception):
    pass


def verify_token(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
    except ValueError as exc:
        raise TokenError("malformed token") from exc
    expected = hmac.new(settings.auth_secret.encode(), body.encode(), hashlib.sha256).digest()
    try:
        supplied = _b64url_decode(sig)
    except Exception as exc:  # noqa: BLE001 - any decode failure is an auth failure
        raise TokenError("malformed signature") from exc
    if not hmac.compare_digest(expected, supplied):
        raise TokenError("bad signature")
    try:
        payload = json.loads(_b64url_decode(body))
    except Exception as exc:  # noqa: BLE001
        raise TokenError("malformed payload") from exc
    if int(payload.get("exp", 0)) < int(time.time()):
        raise TokenError("token expired")
    if payload.get("role") not in ROLES or not payload.get("tenant_id") or not payload.get("sub") or not payload.get("jti"):
        raise TokenError("missing claims")
    return payload
