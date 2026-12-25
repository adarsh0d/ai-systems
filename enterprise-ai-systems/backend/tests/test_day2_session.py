"""Day 2: session-guarded account.

Invariants: identity only from the verified session; editing a customer
ID in the browser changes nothing; tampering with claims breaks the
signature (401); role violations are 403 and audited; logout revokes the
session server-side so the same token dies immediately.
"""

import base64
import json

from tests.conftest import auth, login


def _tamper_role(token: str, role: str) -> str:
    body, sig = token.split(".", 1)
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["role"] = role
    forged = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    return f"{forged}.{sig}"  # old signature over new claims


def test_account_is_derived_from_session(client, acme_operator):
    resp = client.get("/account", headers=auth(acme_operator))
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "operator@acme.example"
    assert body["role"] == "operator"
    assert body["permissions"] == ["read", "create", "update"]
    assert body["tenant"]["id"] == "tenant-acme"


def test_edited_customer_id_in_browser_changes_nothing(client, acme_operator):
    # The classic IDOR: attacker edits the ID in the URL/query.
    resp = client.get(
        "/account?customer_id=user-globex-admin&tenant_id=tenant-globex",
        headers=auth(acme_operator),
    )
    assert resp.status_code == 200
    assert resp.json()["email"] == "operator@acme.example"
    assert resp.json()["tenant"]["id"] == "tenant-acme"


def test_account_without_token_is_401(client):
    assert client.get("/account").status_code == 401


def test_tampered_role_claim_is_401(client, acme_viewer):
    forged = _tamper_role(acme_viewer, "admin")
    resp = client.get("/account", headers=auth(forged))
    assert resp.status_code == 401
    assert "bad signature" in resp.json()["error"]["message"]


def test_expired_token_is_401(client):
    from app.config import settings
    from app.security import issue_token

    old = settings.token_ttl_seconds
    settings.token_ttl_seconds = -10
    try:
        expired = issue_token("user-acme-admin", "tenant-acme", "admin")
    finally:
        settings.token_ttl_seconds = old
    resp = client.get("/account", headers=auth(expired))
    assert resp.status_code == 401
    assert "expired" in resp.json()["error"]["message"]


def test_viewer_delete_is_403_and_audited(client, acme_viewer, acme_admin, acme_operator):
    created = client.post(
        "/cases",
        json={"title": "Day2 audit case", "workflow": "support_order"},
        headers=auth(acme_operator),
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    resp = client.delete(f"/cases/{case_id}", headers=auth(acme_viewer))
    assert resp.status_code == 403

    audit = client.get("/audit?limit=200", headers=auth(acme_admin)).json()["items"]
    denied = [a for a in audit if a["action"] == "auth.forbidden"]
    assert denied, "denied attempt must be audited"
    assert denied[0]["actor_id"] == "user-acme-viewer"


def test_logout_revokes_session_immediately(client):
    token = login(client, "operator@acme.example", "operator123")
    assert client.get("/account", headers=auth(token)).status_code == 200
    out = client.post("/auth/logout", headers=auth(token))
    assert out.status_code == 200
    assert out.json()["session_revoked"] is True
    # Same token, valid signature, not expired — still dead.
    resp = client.get("/account", headers=auth(token))
    assert resp.status_code == 401
    assert "revoked" in resp.json()["error"]["message"]


def test_logout_does_not_kill_other_sessions(client):
    first = login(client, "viewer@acme.example", "viewer123")
    second = login(client, "viewer@acme.example", "viewer123")
    assert first != second  # unique jti per session
    client.post("/auth/logout", headers=auth(first))
    assert client.get("/account", headers=auth(first)).status_code == 401
    assert client.get("/account", headers=auth(second)).status_code == 200


def test_health_reports_day2(client):
    assert client.get("/health").json()["day"] == 2
