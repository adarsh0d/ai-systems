"""Day 1 acceptance tests: auth, RBAC, tenant isolation, validation, audit, health, LLM placeholder."""

from conftest import auth, login


def _create_case(client, token, title="Invoice INV-1001 needs review", workflow="invoice"):
    resp = client.post(
        "/cases", json={"title": title, "workflow": workflow}, headers=auth(token)
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------- health
def test_health_reports_honest_modes(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"]["kind"] == "sqlite-fallback"  # labelled, not dressed as Postgres
    assert "in-memory" in body["cache"]["mode"]  # labelled, not dressed as Redis
    assert body["llm_gateway"]["status"] == "not_configured"
    assert resp.headers.get("x-request-id")


def test_ready(client):
    resp = client.get("/health/ready")
    assert resp.status_code == 200 and resp.json()["ready"] is True


def test_request_id_is_echoed(client):
    resp = client.get("/health", headers={"x-request-id": "req-test-123"})
    assert resp.headers["x-request-id"] == "req-test-123"


# ---------------------------------------------------------------- auth
def test_login_success_returns_tenant_and_role(client):
    resp = client.post(
        "/auth/login", json={"email": "admin@acme.example", "password": "admin123"}
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["tenant_id"] == "tenant-acme"
    assert resp.json()["user"]["role"] == "admin"


def test_login_wrong_password_is_401_structured(client):
    resp = client.post(
        "/auth/login", json={"email": "admin@acme.example", "password": "wrong"}
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"
    assert resp.json()["error"]["request_id"]


def test_missing_token_is_401(client):
    assert client.get("/cases").status_code == 401


def test_tampered_token_is_401(client, acme_admin):
    body, sig = acme_admin.split(".")
    tampered = f"{body}.{'A' * len(sig)}"
    assert client.get("/cases", headers=auth(tampered)).status_code == 401


def test_me_returns_session_tenant(client, globex_admin):
    resp = client.get("/auth/me", headers=auth(globex_admin))
    assert resp.status_code == 200
    assert resp.json()["tenant"]["id"] == "tenant-globex"


# ---------------------------------------------------------------- cases + RBAC
def test_operator_creates_case_scoped_to_own_tenant(client, acme_operator):
    case = _create_case(client, acme_operator)
    assert case["tenant_id"] == "tenant-acme"
    assert case["status"] == "open"


def test_viewer_is_read_only(client, acme_viewer):
    assert client.get("/cases", headers=auth(acme_viewer)).status_code == 200
    resp = client.post(
        "/cases",
        json={"title": "Viewer should not create", "workflow": "invoice"},
        headers=auth(acme_viewer),
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


def test_operator_cannot_delete_admin_can(client, acme_operator, acme_admin):
    case = _create_case(client, acme_operator, title="Delete me case")
    assert client.delete(f"/cases/{case['id']}", headers=auth(acme_operator)).status_code == 403
    assert client.delete(f"/cases/{case['id']}", headers=auth(acme_admin)).status_code == 204
    assert client.get(f"/cases/{case['id']}", headers=auth(acme_admin)).status_code == 404


def test_update_case_status(client, acme_operator):
    case = _create_case(client, acme_operator, title="Loan doc verification case",
                        workflow="loan_verification")
    resp = client.patch(
        f"/cases/{case['id']}", json={"status": "in_progress"}, headers=auth(acme_operator)
    )
    assert resp.status_code == 200 and resp.json()["status"] == "in_progress"


# ---------------------------------------------------------------- tenant isolation
def test_cross_tenant_case_is_404_not_leaked(client, acme_operator, globex_admin):
    case = _create_case(client, acme_operator, title="Acme confidential invoice")
    resp = client.get(f"/cases/{case['id']}", headers=auth(globex_admin))
    assert resp.status_code == 404
    assert client.patch(
        f"/cases/{case['id']}", json={"status": "closed"}, headers=auth(globex_admin)
    ).status_code == 404
    assert client.delete(f"/cases/{case['id']}", headers=auth(globex_admin)).status_code == 404


def test_list_only_shows_own_tenant(client, acme_operator, globex_admin):
    _create_case(client, acme_operator, title="Acme list isolation case")
    globex_items = client.get("/cases", headers=auth(globex_admin)).json()["items"]
    assert all(i["tenant_id"] == "tenant-globex" for i in globex_items)
    assert not any(i["title"] == "Acme list isolation case" for i in globex_items)


def test_client_supplied_tenant_id_is_rejected(client, acme_operator):
    resp = client.post(
        "/cases",
        json={"title": "Spoof attempt", "workflow": "invoice", "tenant_id": "tenant-globex"},
        headers=auth(acme_operator),
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------- validation
def test_validation_errors_are_structured_422(client, acme_operator):
    resp = client.post(
        "/cases", json={"title": "x", "workflow": "not-a-workflow"}, headers=auth(acme_operator)
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]


def test_missing_fields_are_422(client, acme_operator):
    assert client.post("/cases", json={}, headers=auth(acme_operator)).status_code == 422


# ---------------------------------------------------------------- audit
def test_audit_admin_only_and_tenant_scoped(client, acme_admin, acme_operator, globex_admin):
    _create_case(client, acme_operator, title="Audited case")
    assert client.get("/audit", headers=auth(acme_operator)).status_code == 403
    resp = client.get("/audit", headers=auth(acme_admin))
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert items and all(i["tenant_id"] == "tenant-acme" for i in items)
    assert any(i["action"] == "case.create" for i in items)
    globex_items = client.get("/audit", headers=auth(globex_admin)).json()["items"]
    assert all(i["tenant_id"] == "tenant-globex" for i in globex_items)


# ---------------------------------------------------------------- llm placeholder
def test_llm_gateway_is_honest_501(client, acme_operator):
    status = client.get("/llm/status", headers=auth(acme_operator))
    assert status.status_code == 200 and status.json()["status"] == "not_configured"
    resp = client.post("/llm/chat", json={"prompt": "hello"}, headers=auth(acme_operator))
    assert resp.status_code == 501
    assert resp.json()["error"]["code"] == "llm_not_configured"


def test_llm_requires_auth(client):
    assert client.post("/llm/chat", json={"prompt": "hello"}).status_code == 401
