"""Tests for the production practices: ingestion idempotency, evals,
guardrails (PII + ownership + output validation), observability traces,
and reliability (rate limit, timeout/fallback)."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import main
from app.evals import load_golden, run_evals
from app.guardrails import redact_pii, validate_output
from app.reliability import settings

client = TestClient(main.app)

CASE = {
    "case_id": "case-1042", "customer_id": "cust-adarsh",
    "customer_name": "Adarsh Kumar", "customer_email": "adarsh@example.com",
    "order_id": "1042", "product": "Wireless headphones",
    "amount_paid": 129, "currency": "USD",
    "issue": "left earbud is not working",
    "requested_resolution": "replacement", "session_id": "s1",
}
OTHER_CASE = {**CASE, "case_id": "case-2210", "customer_id": "cust-priya",
              "customer_name": "Priya Sharma", "order_id": "2210",
              "session_id": "s2"}


@pytest.fixture(autouse=True)
def clean_state():
    main.reset_state()
    old = (settings.rate_limit_per_minute, settings.stream_chunk_timeout_s,
           settings.stream_total_timeout_s)
    yield
    (settings.rate_limit_per_minute, settings.stream_chunk_timeout_s,
     settings.stream_total_timeout_s) = old
    main.reset_state()


def chat(message, session="s1", **kw):
    return client.post("/chat/stream",
                       json={"session_id": session, "message": message, **kw})


def sse_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines()
            if line.startswith("data: ")]


def reply_text(response):
    return "".join(e["text"] for e in sse_events(response)
                   if e["type"] == "token")


# ---------------------------------------------------------------- ingestion
def test_ingest_creates_case_and_seeds_memory():
    r = client.post("/cases", json=CASE, headers={"Idempotency-Key": "k1"})
    assert r.status_code == 201
    body = r.json()
    assert body["created"] is True and body["case_id"] == "case-1042"
    assert "customer_email" not in body  # PII never echoed
    mem = client.get("/sessions/s1/memory").json()
    assert "order is #1042" in mem["summary"]
    assert "left earbud is not working" in mem["summary"]


def test_ingest_idempotent_same_key_and_case_id():
    first = client.post("/cases", json=CASE, headers={"Idempotency-Key": "k1"})
    again = client.post("/cases", json=CASE, headers={"Idempotency-Key": "k1"})
    by_case_id = client.post("/cases", json=CASE)  # no key, same case_id
    assert first.status_code == 201
    assert again.status_code == 200 and again.json()["created"] is False
    assert again.json()["case_id"] == first.json()["case_id"]
    assert by_case_id.json()["created"] is False
    assert len(main.cases.list()) == 1  # no duplicates on reprocessing
    facts = client.get("/sessions/s1/memory").json()["summary_facts"]
    assert len(facts) == len(set(facts))  # facts not duplicated either


def test_ingest_same_key_different_payload_conflicts():
    client.post("/cases", json=CASE, headers={"Idempotency-Key": "k1"})
    r = client.post("/cases", json={**CASE, "amount_paid": 999},
                    headers={"Idempotency-Key": "k1"})
    assert r.status_code == 409


def test_ingest_validation_rejects_bad_payloads():
    for bad in ({**CASE, "amount_paid": -5},
                {**CASE, "customer_email": "not-an-email"},
                {**CASE, "order_id": "abc"},
                {**CASE, "issue": "x"},
                {**CASE, "requested_resolution": "free-stuff"},
                {k: v for k, v in CASE.items() if k != "customer_id"}):
        assert client.post("/cases", json=bad).status_code == 422, bad
    assert len(main.cases.list()) == 0


def test_ingested_case_recall_after_overflow():
    client.post("/cases", json=CASE, headers={"Idempotency-Key": "k1"})
    for i in range(10):
        chat(f"Question {i} about warranty and delivery options.",
             customer_id="cust-adarsh")
    r = chat("What is my order and my issue?", customer_id="cust-adarsh")
    assert "1042" in reply_text(r)
    assert "left earbud" in reply_text(r)


# ---------------------------------------------------------------- guardrails
def test_pii_redaction_unit():
    text, n = redact_pii(
        "email me at a.b@example.com, call 555-123-4567, "
        "card 4111 1111 1111 1111, ssn 123-45-6789")
    assert n == 4
    for secret in ("a.b@example.com", "555-123-4567", "4111", "123-45-6789"):
        assert secret not in text
    assert "[REDACTED_EMAIL]" in text and "[REDACTED_CARD]" in text


def test_pii_not_stored_in_memory_or_traces():
    r = chat("Hi, my name is Adarsh. Reach me at adarsh@example.com or "
             "555-123-4567. My card is 4111 1111 1111 1111.")
    assert r.status_code == 200
    mem = json.dumps(client.get("/sessions/s1/memory").json())
    traces = json.dumps(client.get("/traces").json())
    for secret in ("adarsh@example.com", "555-123-4567", "4111"):
        assert secret not in mem and secret not in traces
    assert client.get("/traces").json()["traces"][0]["pii_redactions"] >= 3


def test_ownership_case_access():
    client.post("/cases", json=CASE)
    ok = client.get("/cases/case-1042", params={"customer_id": "cust-adarsh"})
    assert ok.status_code == 200
    wrong = client.get("/cases/case-1042",
                       params={"customer_id": "cust-priya"})
    assert wrong.status_code == 403
    anon = client.get("/cases/case-1042")
    assert anon.status_code == 403
    assert client.get("/cases/nope",
                      params={"customer_id": "cust-adarsh"}).status_code == 404


def test_ownership_chat_rejects_other_customers_order():
    client.post("/cases", json=CASE)
    client.post("/cases", json=OTHER_CASE)
    r = chat("What is the status of order 2210?", customer_id="cust-adarsh")
    assert r.status_code == 403
    assert "does not belong" in r.json()["detail"]
    # Own order is fine, and the blocked turn is traced.
    ok = chat("What is my order 1042 status?", customer_id="cust-adarsh")
    assert ok.status_code == 200
    statuses = [t["status"] for t in client.get("/traces").json()["traces"]]
    assert "blocked" in statuses


def test_ownership_chat_rejects_wrong_customer_for_case():
    client.post("/cases", json=CASE)
    r = chat("Hello", customer_id="cust-priya", case_id="case-1042")
    assert r.status_code == 403


def test_output_validation_unit():
    safe, violations = validate_output(
        "Order #2210 details, email a@example.com", allowed_order="1042")
    assert "2210" not in safe and "a@example.com" not in safe
    assert any("foreign_order" in v for v in violations)
    assert any("pii_in_output" in v for v in violations)
    _, violations = validate_output("   ")
    assert "empty_reply" in violations
    safe, violations = validate_output("x" * 5000)
    assert len(safe) <= 4001 and "reply_truncated" in violations


# -------------------------------------------------------------- observability
def test_trace_recorded_per_turn_with_latency_tokens_cost():
    r = chat("Hi, my name is Adarsh. My order number is 1042.")
    done = [e for e in sse_events(r) if e["type"] == "done"][0]
    assert done["trace"]["trace_id"]
    assert done["trace"]["latency_ms"] > 0
    assert done["trace"]["ttft_ms"] is not None
    assert done["trace"]["output_tokens_est"] > 0
    assert done["trace"]["cost_usd_est"] == 0.0  # demo mode is free
    assert r.headers["x-trace-id"] == done["trace"]["trace_id"]
    trace = client.get(f"/traces/{done['trace']['trace_id']}").json()
    assert trace["status"] == "ok" and trace["session_id"] == "s1"
    assert client.get("/traces/does-not-exist").status_code == 404
    metrics = client.get("/metrics").json()
    assert metrics["turns"] == 1 and metrics["error_rate"] == 0.0
    assert metrics["latency_ms_p95"] > 0


# ---------------------------------------------------------------- reliability
def test_rate_limit_returns_429_with_retry_after():
    settings.rate_limit_per_minute = 3
    for _ in range(3):
        assert chat("hello").status_code == 200
    r = chat("hello again")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    # A different session has its own budget.
    assert chat("hello", session="other").status_code == 200


def test_fallback_when_model_fails(monkeypatch):
    async def boom(messages):
        raise RuntimeError("model down")
        yield  # pragma: no cover
    monkeypatch.setattr(main, "stream_reply", boom)
    r = chat("Hello, I need help")
    assert r.status_code == 200
    assert "hit a problem" in reply_text(r)
    done = [e for e in sse_events(r) if e["type"] == "done"][0]
    assert done["fallback"] is True
    trace = client.get("/traces").json()["traces"][0]
    assert trace["status"] == "fallback" and "model down" in trace["error"]


def test_fallback_on_stream_timeout(monkeypatch):
    settings.stream_chunk_timeout_s = 0.05

    async def slow(messages):
        await asyncio.sleep(5)
        yield "too late"
    monkeypatch.setattr(main, "stream_reply", slow)
    r = chat("Hello, I need help")
    assert "hit a problem" in reply_text(r)
    trace = client.get("/traces").json()["traces"][0]
    assert trace["status"] == "fallback" and "TimeoutError" in trace["error"]


def test_fallback_on_empty_model_response(monkeypatch):
    async def empty(messages):
        if False:
            yield ""
    monkeypatch.setattr(main, "stream_reply", empty)
    r = chat("Hello")
    assert "hit a problem" in reply_text(r)


# ---------------------------------------------------------------------- evals
def test_golden_set_shape():
    golden = load_golden()
    assert golden["pass_threshold"] == 0.8
    assert len(golden["cases"]) >= 5
    for case in golden["cases"]:
        assert case["expected_summary_facts"] and case["expected_reply_facts"]


def test_eval_runner_scores_recall_and_passes():
    report = asyncio.run(run_evals())
    assert report["passed"] is True
    assert report["recall_accuracy"] >= report["pass_threshold"]
    assert report["facts_total"] > 0
    for result in report["results"]:
        assert result["turns_folded_into_summary"] > 0


def test_eval_threshold_failure_is_reported():
    report = asyncio.run(run_evals(threshold=1.01))
    assert report["passed"] is False


def test_eval_endpoint():
    r = client.post("/evals/run")
    assert r.status_code == 200
    body = r.json()
    assert body["passed"] is True and body["cases"] >= 5
    assert 0 <= body["recall_accuracy"] <= 1
