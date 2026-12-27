import pytest
from fastapi.testclient import TestClient
from app.explainer import validate_explanation
from app.main import app
from app.matching import mask_account, reconcile
from app.models import Explanation, LedgerEntry, Settlement
from app.service import run_evals

client = TestClient(app)
H = {"x-tenant": "t1", "x-user": "ops@x.example", "x-role": "operator"}
REV = {"x-tenant": "t1", "x-user": "fin@x.example", "x-role": "reviewer"}

def batch():
    return {"batch_id": "b1",
            "ledger": [{"entry_id": "l1", "reference": "INV-1", "counterparty": "Acme",
                        "amount_cents": 10000, "due_date": "2026-12-20",
                        "account_ref": "4111111111114242"}],
            "settlements": [{"settlement_id": "s1", "reference": "INV-1",
                             "counterparty": "Acme", "amount_cents": 9710,
                             "fee_cents": 290, "settled_date": "2026-12-21"}]}

def test_fee_exception_is_deterministic():
    r = client.post("/ingest", json=batch(), headers={**H, "idempotency-key": "k1"})
    assert r.status_code == 200 and r.json()["exceptions"] == 1
    d = client.get("/dashboard", headers=H).json()
    assert d["exceptions"][0]["kind"] == "amount_mismatch"
    assert d["exceptions"][0]["adjustment_cents"] == -290

def test_ingest_replay_and_conflict():
    r = client.post("/ingest", json=batch(), headers={**H, "idempotency-key": "k1"})
    assert r.json()["replayed"] is True
    bad = batch(); bad["batch_id"] = "other"
    r = client.post("/ingest", json=bad, headers={**H, "idempotency-key": "k1"})
    assert r.status_code == 409

def test_explain_cited_and_masked():
    exc = client.get("/dashboard", headers=H).json()["exceptions"][0]
    out = client.post(f"/exceptions/{exc['exception_id']}/explain", headers=H).json()
    claims = out["exception"]["explanation"]["claims"]
    assert all(c["citation_ids"] for c in claims)
    assert "4111111111114242" not in str(out) and "****4242" in str(out)

def test_uncited_claim_rejected():
    exp = Explanation(exception_id="e", proposed_action="x", confidence=0.5,
                      claims=[{"text": "trust me", "citation_ids": ["ev-nope"]}])
    with pytest.raises(ValueError):
        validate_explanation(exp, {"ev-real": "fact"})

def test_approve_exactly_once_and_role_gate():
    exc = client.get("/dashboard", headers=H).json()["exceptions"][0]
    url = f"/exceptions/{exc['exception_id']}/approve"
    assert client.post(url, json={"exception_version": 1},
                       headers={**H, "idempotency-key": "a1"}).status_code == 403
    r1 = client.post(url, json={"exception_version": 1},
                     headers={**REV, "idempotency-key": "a1"})
    r2 = client.post(url, json={"exception_version": 1},
                     headers={**REV, "idempotency-key": "a1"})
    assert r1.json()["adjustment"]["amount_cents"] == -290
    assert r2.json()["replayed"] is True
    assert len(client.get("/dashboard", headers=H).json()["adjustments"]) == 1

def test_cross_tenant_404():
    exc = client.get("/dashboard", headers=H).json()["exceptions"][0]
    r = client.post(f"/exceptions/{exc['exception_id']}/explain",
                    headers={**H, "x-tenant": "other"})
    assert r.status_code == 404

def test_matching_kinds_and_evals():
    led = [LedgerEntry(entry_id="l", reference="R", counterparty="A",
                       amount_cents=500, due_date="2026-12-01")]
    assert reconcile(led, [])["exceptions"][0]["kind"] == "missing_settlement"
    s = Settlement(settlement_id="s", reference="R", counterparty="A",
                   amount_cents=500, settled_date="2026-12-20")
    assert reconcile(led, [s])["exceptions"][0]["kind"] == "late_settlement"
    assert mask_account("4111111111114242") == "acct ****4242"
    ev = run_evals()
    assert ev["gate"] and ev["passed"] == ev["total"] == 6
