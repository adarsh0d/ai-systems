def headers(**overrides):
    data = {
        "X-Tenant-ID": "tenant-test",
        "X-User-ID": "reviewer-test",
        "X-Role": "reviewer",
    }
    data.update(overrides)
    return data


def application():
    return {
        "application_id": "app-test-001",
        "applicant_name": "Taylor Example",
        "monthly_income": 8000,
        "monthly_obligations": 1800,
        "requested_loan_amount": 20000,
        "documents": ["identity.pdf", "income-paystub.pdf"],
        "document_text": "identity verified; recent income paystub",
    }


def test_workflow_happy_path_and_review(client):
    response = client.post(
        "/workflows",
        json=application(),
        headers={**headers(), "Idempotency-Key": "key-happy"},
    )
    assert response.status_code == 202
    workflow_id = response.json()["workflow_id"]

    # TestClient executes BackgroundTasks before returning the response.
    status = client.get(f"/workflows/{workflow_id}", headers=headers())
    assert status.status_code == 200
    assert status.json()["status"] == "pending_human_review"
    assert status.json()["result"]["debt_to_income_ratio"] == 0.225

    review = client.post(
        f"/workflows/{workflow_id}/resume",
        json={"decision": "approve", "reason": "Synthetic demo review passed."},
        headers=headers(),
    )
    assert review.status_code == 200
    assert review.json()["status"] == "approved"

    audit = client.get(f"/workflows/{workflow_id}/audit", headers=headers())
    assert audit.status_code == 200
    assert any(row["action"] == "human_review.submitted" for row in audit.json())


def test_idempotency_returns_existing_workflow(client):
    first = client.post(
        "/workflows", json=application(),
        headers={**headers(), "Idempotency-Key": "same-key"},
    )
    second = client.post(
        "/workflows", json=application(),
        headers={**headers(), "Idempotency-Key": "same-key"},
    )
    assert first.json()["workflow_id"] == second.json()["workflow_id"]
    assert first.json()["created"] is True
    assert second.json()["created"] is False


def test_idempotency_conflict(client):
    client.post(
        "/workflows", json=application(),
        headers={**headers(), "Idempotency-Key": "conflict-key"},
    )
    changed = application()
    changed["monthly_income"] = 9000
    response = client.post(
        "/workflows", json=changed,
        headers={**headers(), "Idempotency-Key": "conflict-key"},
    )
    assert response.status_code == 409


def test_tenant_isolation(client):
    response = client.post(
        "/workflows", json=application(),
        headers={**headers(), "Idempotency-Key": "tenant-key"},
    )
    workflow_id = response.json()["workflow_id"]
    other_tenant = client.get(
        f"/workflows/{workflow_id}",
        headers=headers(**{"X-Tenant-ID": "other-tenant"}),
    )
    assert other_tenant.status_code == 404


def test_reviewer_role_required(client):
    response = client.post(
        "/workflows", json=application(),
        headers={**headers(), "Idempotency-Key": "role-key"},
    )
    workflow_id = response.json()["workflow_id"]
    denied = client.post(
        f"/workflows/{workflow_id}/resume",
        json={"decision": "approve", "reason": "Attempt"},
        headers=headers(**{"X-Role": "applicant"}),
    )
    assert denied.status_code == 403
