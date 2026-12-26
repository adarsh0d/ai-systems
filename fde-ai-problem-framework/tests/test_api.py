import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402

client = TestClient(app)


def login(email: str) -> dict:
    response = client.post("/auth/login", json={"email": email, "password": "demo-password"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_health_and_framework():
    assert client.get("/health").json()["status"] == "ok"
    body = client.get("/framework").json()
    assert body["checklist_ready"] and body["decomposition_problems"] == []


def test_claim_flow_tenant_isolation_and_spoof_rejection():
    operator = login("operator@insurer-a")
    other = login("operator@insurer-b")
    created = client.post("/claims", headers=operator, json={
        "case_id": "API-1",
        "document_text": "Claimant: A Rao Amount: $900 Incident: pipe",
        "name_on_id": "A Rao", "has_invoice": True,
    })
    assert created.status_code == 200
    assert created.json()["decision"] == "approved"
    assert client.get("/claims/API-1", headers=operator).status_code == 200
    assert client.get("/claims/API-1", headers=other).status_code == 404
    spoof = client.post("/claims", headers=operator, json={
        "case_id": "API-2", "tenant_id": "insurer-b",
        "document_text": "x", "name_on_id": "A Rao",
    })
    assert spoof.status_code == 422
    unauthenticated = client.post("/claims", json={
        "case_id": "API-3", "document_text": "x", "name_on_id": "A Rao",
    })
    assert unauthenticated.status_code == 401


def test_payment_approval_and_idempotency_over_http():
    operator = login("operator@insurer-a")
    admin = login("admin@insurer-a")
    client.post("/claims", headers=operator, json={
        "case_id": "API-9",
        "document_text": "Claimant: B Khan Amount: $4500 Incident: roof",
        "name_on_id": "B Khan", "has_invoice": True,
    })
    assert client.post("/claims/API-9/pay", headers=operator,
                       json={"amount": 4500}).status_code == 403
    assert client.post("/claims/API-9/approve-payment", headers=operator,
                       json={"amount": 4500}).status_code == 403  # admin only
    assert client.post("/claims/API-9/approve-payment", headers=admin,
                       json={"amount": 4500}).status_code == 200
    paid = client.post("/claims/API-9/pay", headers=operator, json={"amount": 4500})
    assert paid.status_code == 200 and paid.json()["executed_now"]
    replay = client.post("/claims/API-9/pay", headers=operator, json={"amount": 4500})
    assert replay.json()["executed_now"] is False


def test_evals_and_metrics_endpoints():
    assert client.get("/evals").json()["summary"] == "4/4 evals passed"
    assert "counters" in client.get("/metrics").json()
