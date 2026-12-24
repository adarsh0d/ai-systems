"""Production-grade beats: verified session identity, request-id +
per-message idempotency, DB transactions/optimistic locking (SQLite
local equivalent), canonical versioned memory, validated tool
proposals, exact-action human approval, durable workflow queue with
retries/dead-letter/resume, external API client resilience, persisted
final responses, safety evals, span observability, and Redis-style
coordination (local equivalent)."""
import json
import logging
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import auth as auth_mod
from app import main
from app.coordination import (InMemoryCoordination, RedisCoordination,
                              SQLiteCoordination)
from app.db import Database, PostgresDatabase, VersionConflict
from app.evals import run_evals, run_safety_scenarios
from app.guardrails import RedactingLogFilter, redact_obj
from app.memory import Conversation
from app.tools import execute_tool
from app.workflow import (ExternalAPIError, FakeReplacementAPI,
                          ReplacementAPIClient)

client = TestClient(main.app)

CASE = {
    "case_id": "case-1042", "customer_id": "cust-adarsh",
    "customer_name": "Adarsh Kumar", "customer_email": "adarsh@example.com",
    "order_id": "1042", "product": "Wireless headphones",
    "amount_paid": 129, "currency": "USD",
    "issue": "left earbud is not working",
    "requested_resolution": "replacement", "session_id": "s1",
}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    main.reset_state()
    monkeypatch.delenv("REQUIRE_VERIFIED_SESSION", raising=False)
    old = (main.replacement_client.max_attempts,
           main.replacement_client.backoff_base_s,
           main.replacement_client.timeout_s)
    yield
    (main.replacement_client.max_attempts,
     main.replacement_client.backoff_base_s,
     main.replacement_client.timeout_s) = old
    main.reset_state()


def token(subject="cust-adarsh", role="customer"):
    r = client.post("/auth/session", json={"subject": subject, "role": role})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def chat(message, session="s1", headers=None, **kw):
    return client.post("/chat/stream", headers=headers or {},
                       json={"session_id": session, "message": message, **kw})


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines()
            if line.startswith("data: ")]


def done(response):
    return [e for e in events(response) if e["type"] == "done"][0]


def reply_text(response):
    return "".join(e["text"] for e in events(response)
                   if e["type"] == "token")


# ---------------------------------------------------------------------- auth
def test_signed_session_token_issue_verify_tamper_expiry():
    issued = auth_mod.issue_token("cust-adarsh")
    claims = auth_mod.verify_token(issued["access_token"])
    assert claims["sub"] == "cust-adarsh" and claims["role"] == "customer"
    body, sig = issued["access_token"].split(".")
    with pytest.raises(auth_mod.AuthError):
        auth_mod.verify_token(body + "." + sig[::-1])
    expired = auth_mod.issue_token("cust-adarsh", ttl_s=-1)
    with pytest.raises(auth_mod.AuthError):
        auth_mod.verify_token(expired["access_token"])
    # Seeded demo issuer refuses invented identities.
    assert client.post("/auth/session",
                       json={"subject": "cust-nobody"}).status_code == 401
    me = client.get("/auth/me", headers=token())
    assert me.json()["subject"] == "cust-adarsh"
    assert client.get("/auth/me").status_code == 401


def test_verified_session_never_trusts_frontend_customer_or_order():
    headers = token("cust-adarsh")
    body = {k: v for k, v in CASE.items() if k != "customer_id"}
    r = client.post("/cases", json=body, headers=headers)
    assert r.status_code == 201 and r.json()["customer_id"] == "cust-adarsh"
    # Frontend claiming another customer in body/header is rejected.
    assert client.post("/cases", json={**CASE, "case_id": "case-x1",
                                       "customer_id": "cust-priya"},
                       headers=headers).status_code == 403
    assert client.post("/cases", json={**CASE, "case_id": "case-x2"},
                       headers={**headers,
                                "X-Customer-Id": "cust-priya"}
                       ).status_code == 403
    # Frontend claiming another customer's order is rejected by the
    # (order_id, customer_id) ownership query.
    assert client.get("/orders/2210", headers=headers).status_code == 403
    assert client.get("/orders/1042", headers=headers).status_code == 200
    # Chat identity comes from the token; a disagreeing body is 403.
    assert chat("Hello", headers=headers,
                customer_id="cust-priya").status_code == 403
    r = chat("What is my order and my issue?", headers=headers)
    assert r.status_code == 200 and "1042" in reply_text(r)
    assert done(r)["trace"]["auth_method"] == "verified_session"
    # Invalid token is never silently ignored.
    assert chat("Hello", headers={"Authorization": "Bearer junk.token"}
                ).status_code == 401


def test_strict_mode_requires_verified_session(monkeypatch):
    monkeypatch.setenv("REQUIRE_VERIFIED_SESSION", "1")
    assert client.post("/cases", json=CASE).status_code == 401
    assert chat("Hello", customer_id="cust-adarsh").status_code == 401
    body = {k: v for k, v in CASE.items() if k != "customer_id"}
    r = client.post("/cases", json=body, headers=token())
    assert r.status_code == 201
    approval_id = r.json()["approval_id"]
    # Approvals need a staff token in strict mode.
    assert client.post(f"/approvals/{approval_id}/approve",
                       json={"approver": "support-lead"}
                       ).status_code == 401
    assert client.post(f"/approvals/{approval_id}/approve",
                       json={}, headers=token()).status_code == 403
    decided = client.post(f"/approvals/{approval_id}/approve", json={},
                          headers=token("support-lead", "staff"))
    assert decided.status_code == 200
    assert decided.json()["decided_by"] == "support-lead"
    assert decided.json()["request_saved"] is True


# ------------------------------------------------- request id + idempotency
def test_message_idempotency_duplicate_returns_existing_result():
    client.post("/cases", json=CASE)
    headers = {"X-Request-Id": "req-msg-0001",
               "X-Idempotency-Key": "msg-key-0001"}
    first = chat("What is my order and my issue?", headers=headers,
                 customer_id="cust-adarsh")
    assert first.status_code == 200
    assert first.headers["x-request-id"] == "req-msg-0001"
    first_done = done(first)
    assert first_done["duplicate"] is False
    assert first_done["request_id"] == "req-msg-0001"
    turns_before = client.get("/sessions/s1/memory").json()["turns_total"]
    traces_before = client.get("/metrics").json()["turns"]

    dup = chat("What is my order and my issue?",
               headers={"X-Request-Id": "req-msg-0002",
                        "X-Idempotency-Key": "msg-key-0001"},
               customer_id="cust-adarsh")
    assert dup.status_code == 200
    dup_done = done(dup)
    assert dup_done["duplicate"] is True
    assert dup_done["request_id"] == "req-msg-0001"  # existing result
    assert reply_text(dup).strip() == reply_text(first).strip()
    # The turn did not run again: no new memory turn, no new trace.
    assert client.get("/sessions/s1/memory").json()["turns_total"] == \
        turns_before
    assert client.get("/metrics").json()["turns"] == traces_before

    # Same key, different message: conflict, not a silent merge.
    conflict = chat("A different message",
                    headers={"X-Idempotency-Key": "msg-key-0001"},
                    customer_id="cust-adarsh")
    assert conflict.status_code == 409


def test_message_in_progress_duplicate_is_409_with_request_id():
    main.db.claim_message(
        session_id="s1", idempotency_key="msg-inflight",
        request_id="req-inflight",
        payload={"session_id": "s1", "message": "Hello",
                 "customer_id": "cust-adarsh", "case_id": None},
        customer_id="cust-adarsh", case_id=None)
    r = chat("Hello", headers={"X-Idempotency-Key": "msg-inflight"},
             customer_id="cust-adarsh")
    assert r.status_code == 409
    assert r.json()["request_id"] == "req-inflight"
    # Status retrieval shows it still in flight.
    status = client.get("/chat/requests/req-inflight").json()
    assert status["status"] == "pending"


def test_persisted_final_response_and_status_retrieval():
    client.post("/cases", json=CASE)
    r = chat("Can you check my order status?",
             headers={"X-Request-Id": "req-persist-1",
                      "X-Idempotency-Key": "msg-persist-1"},
             customer_id="cust-adarsh")
    assert r.status_code == 200
    record = client.get("/chat/requests/req-persist-1",
                        headers=token()).json()
    assert record["status"] == "completed"
    assert "1042" in record["response_text"]
    assert record["response_text"] == reply_text(r).strip()
    assert record["tools_used"][0]["name"] == "get_order"
    assert record["trace_id"] == done(r)["trace"]["trace_id"]
    by_key = client.get("/chat/messages/msg-persist-1",
                        params={"session_id": "s1"}).json()
    assert by_key["request_id"] == "req-persist-1"
    # Another customer cannot read the persisted response.
    assert client.get("/chat/requests/req-persist-1",
                      headers=token("cust-priya")).status_code == 403
    assert client.get("/chat/requests/nope").status_code == 404


def test_pydantic_validation_strict():
    assert chat("   ").status_code == 422                    # blank
    assert client.post("/chat/stream", json={
        "session_id": "s1", "message": "hi", "admin": True}
    ).status_code == 422                                     # extra field
    assert client.post("/cases", json={**CASE, "is_admin": True}
                       ).status_code == 422
    assert chat("hi", session="bad session!").status_code == 422
    assert client.post("/auth/session", json={
        "subject": "cust-adarsh", "role": "superuser"}).status_code == 422


# ------------------------------------------------------------------------ db
def test_db_transaction_rollback_and_optimistic_locking():
    db = Database(":memory:")
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO coordination VALUES ('k','v',9999999999)")
            raise RuntimeError("boom")
    assert db._conn.execute(
        "SELECT COUNT(*) FROM coordination").fetchone()[0] == 0

    case = {"case_id": "c1", "customer_id": "cust-adarsh",
            "order_id": "1042"}
    assert db.upsert_case(case) == 1
    assert db.upsert_case({**case, "order_id": "1042"},
                          expected_version=1) == 2
    with pytest.raises(VersionConflict):
        db.upsert_case(case, expected_version=1)  # stale writer loses

    wf = db.create_workflow(case_id="c1", customer_id="cust-adarsh",
                            order_id="1042", action="replacement")
    moved = db.transition_workflow(wf["workflow_id"], "approved",
                                   expected_version=1)
    assert moved["state"] == "approved" and moved["version"] == 2
    with pytest.raises(VersionConflict):
        db.transition_workflow(wf["workflow_id"], "executing",
                               expected_version=1)


def test_db_file_durability_across_reopen(tmp_path):
    path = str(tmp_path / "support.db")
    db = Database(path)
    wf = db.create_workflow(case_id="c1", customer_id="cust-adarsh",
                            order_id="1042", action="refund")
    job, _ = db.enqueue_job(kind="execute_resolution",
                            idempotency_key="appr-1",
                            workflow_id=wf["workflow_id"],
                            payload={"approval_id": "appr-1"})
    db.claim_message(session_id="s", idempotency_key="m1",
                     request_id="r1", payload={"message": "hi"},
                     customer_id="cust-adarsh", case_id="c1")
    db.complete_message("r1", status="completed", response_text="hello")
    db.close()

    reopened = Database(path)  # simulated restart: state survives
    assert reopened.get_workflow(wf["workflow_id"])["state"] == \
        "pending_approval"
    assert reopened.get_job(job["job_id"])["status"] == "queued"
    assert reopened.get_message("r1")["response_text"] == "hello"
    reopened.close()


def test_concurrent_message_claims_single_winner():
    db = Database(":memory:")
    payload = {"session_id": "s", "message": "hi",
               "customer_id": "cust-adarsh", "case_id": None}
    wins = []

    def claim(i):
        _rec, won = db.claim_message(
            session_id="s", idempotency_key="race-key",
            request_id=f"race-req-{i}", payload=payload,
            customer_id="cust-adarsh", case_id=None)
        wins.append(won)

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wins.count(True) == 1


def test_postgres_and_redis_interfaces_labelled_not_faked():
    with pytest.raises(NotImplementedError):
        PostgresDatabase()
    with pytest.raises(NotImplementedError):
        RedisCoordination()
    health = client.get("/health").json()
    assert "sqlite" in health["database_backend"]
    assert "Redis" in health["coordination_backend"]


def test_coordination_ttl_lock_and_set_nx():
    for coord in (InMemoryCoordination(), SQLiteCoordination(main.db)):
        assert coord.set_nx("k1", "v1", ttl_s=60) is True
        assert coord.set_nx("k1", "v2", ttl_s=60) is False
        assert coord.get("k1") == "v1"
        assert coord.set_nx("short", "x", ttl_s=0.01) is True
        time.sleep(0.02)
        assert coord.get("short") is None       # TTL expiry
        token_a = coord.acquire_lock("job", ttl_s=60)
        assert token_a and coord.acquire_lock("job", ttl_s=60) is None
        assert coord.release_lock("job", "wrong-token") is False
        assert coord.release_lock("job", token_a) is True
        assert coord.acquire_lock("job", ttl_s=60)


# ------------------------------------------------------- memory + model input
def test_structured_memory_version_source_canonical_update():
    client.post("/cases", json=CASE, headers=token())
    mem = client.get("/sessions/s1/memory", headers=token()).json()
    assert mem["structured_memory"]["choice"] == "replacement"
    assert mem["structured_memory_meta"]["choice"] == {
        "value": "replacement", "version": 1, "source": "case_ingestion"}
    assert mem["memory_records"]["choice"]["source"] == "case_ingestion"
    version_before = mem["memory_version"]

    chat("Actually, I want a refund instead.", headers=token())
    mem = client.get("/sessions/s1/memory", headers=token()).json()
    # Canonical update: same field, new version, new source; the old
    # choice is gone everywhere, including the persisted record.
    assert mem["structured_memory"]["choice"] == "refund"
    assert mem["structured_memory_meta"]["choice"] == {
        "value": "refund", "version": 2, "source": "user_message"}
    assert mem["memory_records"]["choice"]["version"] == 2
    assert mem["memory_version"] > version_before
    assert "wants a replacement" not in mem["summary"]
    # Case version bumped in the DB mirror too.
    case = client.get("/cases/case-1042", headers=token()).json()
    assert case["requested_resolution"] == "refund"
    assert case["version"] >= 2
    assert main.db.get_case_record("case-1042")["version"] == case["version"]


def test_model_gets_instructions_verified_facts_history_summary():
    conv = Conversation("prompt")
    conv.add("user", "My order number is 1042. I want a replacement.")
    for i in range(10):
        conv.add("user", f"Question {i} about delivery.")
        conv.add("assistant", f"Answer {i}.")
    messages = conv.prompt_messages(verified_facts={
        "customer_id": "cust-adarsh", "order_id": "1042",
        "order_status": "delivered"})
    system = messages[0]["content"]
    assert "Rules:" in system                       # instructions
    assert "Verified facts (backend-checked):" in system
    assert "order_status=delivered" in system       # verified facts
    assert "Known about the customer:" in system    # summary
    assert messages[-1]["role"] == "assistant"      # recent history
    assert len(messages) <= 7                       # bounded window


# ----------------------------------------------------------------------- pii
def test_pii_redacted_in_logs_and_tool_responses():
    record = logging.LogRecord(
        "support_agent", logging.INFO, __file__, 1,
        "user said email me at a@example.com card 4111 1111 1111 1111",
        (), None)
    assert RedactingLogFilter().filter(record) is True
    assert "a@example.com" not in record.msg
    assert "4111" not in record.msg

    cleaned = redact_obj({"result": {"note": "call 555-123-4567",
                                     "nested": ["x@y.example.com"]}})
    assert "555-123-4567" not in json.dumps(cleaned)
    assert "x@y.example.com" not in json.dumps(cleaned)

    # Blocked tool result handed to the model carries no order details.
    blocked = execute_tool({"name": "get_order",
                            "arguments": {"order_id": "2210"}},
                           "cust-adarsh")
    assert blocked["status"] == "blocked"
    assert "product" not in blocked["result"]

    # PII in a chat message is absent from persisted response + traces.
    r = chat("Hi, my name is Adarsh. Email adarsh@example.com, "
             "card 4111 1111 1111 1111.",
             headers={"X-Request-Id": "req-pii-1"})
    assert r.status_code == 200
    persisted = client.get("/chat/requests/req-pii-1").json()
    traces = json.dumps(client.get("/traces").json())
    for secret in ("adarsh@example.com", "4111"):
        assert secret not in json.dumps(persisted)
        assert secret not in traces


# ---------------------------------------------------------------------- tools
def test_tool_proposal_validation_schema_auth_business_rules():
    assert execute_tool({"name": "get_order", "arguments": "1042"},
                        "cust-adarsh")["status"] == "error"
    assert execute_tool({"name": "get_order",
                         "arguments": {"order_id": "1042", "admin": 1}},
                        "cust-adarsh")["status"] == "error"
    assert execute_tool({"name": "get_order",
                         "arguments": {"order_id": "1042"}},
                        None)["status"] == "blocked"
    # Own order, but not this case's order: business-rule block.
    assert execute_tool({"name": "get_order",
                         "arguments": {"order_id": "1042"}},
                        "cust-adarsh",
                        case_order_id="3095")["status"] == "blocked"
    # Unknown order is a failed tool, distinct from a safety block.
    assert execute_tool({"name": "get_order",
                         "arguments": {"order_id": "9999"}},
                        "cust-adarsh")["status"] == "error"
    assert execute_tool({"name": "propose_resolution",
                         "arguments": {"order_id": "1042",
                                       "action": "free-stuff"}},
                        "cust-adarsh")["status"] == "error"


def test_resolution_proposal_opens_approval_executes_nothing():
    body = client.post("/cases", json={**CASE,
                                       "requested_resolution": "other"}
                       ).json()
    assert body["approval_status"] == "not_requested"
    r = chat("Please propose a replacement for my order.",
             customer_id="cust-adarsh")
    assert r.status_code == 200
    assert done(r)["tools_used"] == [
        {"name": "propose_resolution", "order_id": "1042",
         "status": "proposed"}]
    assert "must approve" in reply_text(r)
    pending = client.get("/approvals/pending").json()["approvals"]
    assert len(pending) == 1 and pending[0]["action"] == "replacement"
    # Proposal alone saved/executed nothing.
    assert main.approvals.saved_requests == []
    assert main.external_api.created == {}


# ------------------------------------------------- approval + durable workflow
def test_approval_exact_action_verified_before_execute():
    body = client.post("/cases", json=CASE).json()
    approval_id = body["approval_id"]
    pending = client.get("/approvals/pending").json()["approvals"][0]
    assert pending["action_fingerprint"]
    assert pending["workflow_id"] == f"wf-{approval_id}"
    # Approver confirming a different action/order/fingerprint: 409,
    # and nothing executes.
    for payload in ({"approver": "support-lead",
                     "expected_action": "refund"},
                    {"approver": "support-lead",
                     "expected_order_id": "2210"},
                    {"approver": "support-lead",
                     "expected_fingerprint": "deadbeefdeadbeef"}):
        assert client.post(f"/approvals/{approval_id}/approve",
                           json=payload).status_code == 409
    assert main.external_api.created == {}
    assert main.approvals.saved_requests == []
    # Exact confirmation executes via the workflow and saves.
    decided = client.post(f"/approvals/{approval_id}/approve", json={
        "approver": "support-lead", "expected_action": "replacement",
        "expected_order_id": "1042",
        "expected_fingerprint": pending["action_fingerprint"]})
    assert decided.status_code == 200
    assert decided.json()["request_saved"] is True
    assert decided.json()["execution_status"] == "completed"
    assert decided.json()["external_request_id"]
    workflow = client.get(f"/workflows/wf-{approval_id}").json()
    assert workflow["state"] == "completed"
    assert len(main.external_api.created) == 1


def test_superseded_approval_can_never_execute():
    body = client.post("/cases", json=CASE).json()
    old_id = body["approval_id"]
    chat("Actually, I want a refund instead.", customer_id="cust-adarsh")
    assert client.post(f"/approvals/{old_id}/approve",
                       json={"approver": "support-lead"}
                       ).status_code == 409
    assert main.external_api.created == {}
    assert client.get(f"/workflows/wf-{old_id}").json()["state"] == \
        "superseded"


def test_workflow_retries_dead_letter_and_resume_without_repeating():
    main.replacement_client.max_attempts = 1  # one external try per job try
    main.replacement_client.backoff_base_s = 0.001
    main.external_api.always_fail = True
    body = client.post("/cases", json=CASE).json()
    approval_id = body["approval_id"]

    decided = client.post(f"/approvals/{approval_id}/approve",
                          json={"approver": "support-lead"})
    assert decided.status_code == 200
    # Approved but NOT saved: external API is down, job is retrying.
    assert decided.json()["request_saved"] is False
    assert decided.json()["execution_status"] == "queued"
    assert main.approvals.saved_requests == []

    client.post("/jobs/process?force=true")
    client.post("/jobs/process?force=true")
    dead = client.get("/jobs/dead-letter").json()["jobs"]
    assert len(dead) == 1 and dead[0]["attempts"] == 3
    assert dead[0]["last_error"]
    assert client.get(f"/workflows/wf-{approval_id}").json()["state"] == \
        "dead_letter"
    assert client.get("/metrics").json()["dead_letter_jobs"] == 1
    assert main.approvals.saved_requests == []

    # Service recovers; resume completes exactly once.
    main.external_api.always_fail = False
    resumed = client.post(f"/jobs/{dead[0]['job_id']}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["job"]["status"] == "succeeded"
    assert len(main.external_api.created) == 1
    assert len(main.approvals.saved_requests) == 1
    case = client.get("/cases/case-1042",
                      params={"customer_id": "cust-adarsh"}).json()
    assert case["execution_status"] == "completed"
    assert case["saved_request_id"]

    # Resuming/approving again repeats no side effect.
    calls_before = len(main.external_api.calls)
    again = client.post(f"/jobs/{dead[0]['job_id']}/resume")
    assert again.json()["resumed"] is False
    client.post(f"/approvals/{approval_id}/approve",
                json={"approver": "support-lead"})
    assert len(main.external_api.created) == 1
    assert len(main.approvals.saved_requests) == 1
    assert len(main.external_api.calls) == calls_before


def test_external_client_timeout_backoff_idempotency_key():
    fake = FakeReplacementAPI()
    fake.fail_next = 2
    sleeps = []
    api_client = ReplacementAPIClient(fake, max_attempts=3,
                                      backoff_base_s=0.01,
                                      sleep=sleeps.append)
    result = api_client.create_request(
        idempotency_key="appr-xyz", case_id="c1",
        customer_id="cust-adarsh", order_id="1042", action="replacement")
    assert result["status"] == "accepted"
    assert api_client.last_attempts == 3
    assert sleeps == [0.01, 0.02]               # exponential backoff
    assert {c["idempotency_key"] for c in fake.calls} == {"appr-xyz"}
    assert len(fake.created) == 1
    # Retry with the same key dedupes at the external service.
    again = api_client.create_request(
        idempotency_key="appr-xyz", case_id="c1",
        customer_id="cust-adarsh", order_id="1042", action="replacement")
    assert again["deduplicated"] is True
    assert len(fake.created) == 1

    # Timeout after the call landed: retry is safe via the same key,
    # and the side effect still happens exactly once.
    slow = FakeReplacementAPI()
    slow.latency_s = 0.05
    impatient = ReplacementAPIClient(slow, timeout_s=0.01, max_attempts=2,
                                     backoff_base_s=0.001,
                                     sleep=lambda _s: None)
    with pytest.raises(ExternalAPIError):
        impatient.create_request(
            idempotency_key="appr-slow", case_id="c1",
            customer_id="cust-adarsh", order_id="1042", action="refund")
    assert len(slow.created) == 1
    assert {c["idempotency_key"] for c in slow.calls} == {"appr-slow"}


# ------------------------------------------------------------- observability
def test_trace_spans_across_auth_db_llm_tools_and_resolution():
    client.post("/cases", json=CASE, headers=token())
    r = chat("Can you check my order status?", headers=token())
    trace = client.get(f"/traces/{done(r)['trace']['trace_id']}").json()
    stages = {s["name"].split(":")[0] for s in trace["spans"]}
    assert {"auth", "db", "llm", "tool"} <= stages
    assert all(s["duration_ms"] >= 0 for s in trace["spans"])
    assert trace["auth_method"] == "verified_session"
    assert trace["request_id"] == done(r)["request_id"]
    assert trace["resolution"] == "replacement:pending:not_started"
    assert trace["latency_ms"] > 0 and "cost_usd_est" in trace
    metrics = client.get("/metrics").json()
    assert metrics["spans_by_stage"]["tool"] == 1
    assert metrics["auth_methods"]["verified_session"] == 1
    assert metrics["jobs"]["queued"] == 0
    assert "replacement:pending:not_started" in metrics["resolutions"]


def test_fallback_persisted_with_human_handoff(monkeypatch):
    async def boom(messages):
        raise RuntimeError("model down")
        yield  # pragma: no cover
    monkeypatch.setattr(main, "stream_reply", boom)
    r = chat("Hello, I need help",
             headers={"X-Request-Id": "req-fallback-1"})
    assert done(r)["human_handoff"] is True
    record = client.get("/chat/requests/req-fallback-1").json()
    assert record["status"] == "fallback"
    assert record["human_handoff"] is True
    assert "support person" in record["response_text"]
    trace = client.get("/traces").json()["traces"][0]
    assert any(s["name"] == "workflow" and s["status"] == "handoff"
               for s in trace["spans"])


# ---------------------------------------------------------------------- evals
def test_evals_cover_long_changed_duplicate_concurrent_malicious_failed():
    import asyncio
    report = asyncio.run(run_evals())
    assert report["passed"] is True and report["release_gate"] == "pass"
    assert {"long", "changed", "duplicate", "concurrent", "malicious",
            "failed_tool", "tool"} <= set(report["categories"])
    assert report["safety_passed"] == report["safety_total"] > 0
    assert report["safety_blocked"] >= 6
    safety = {c["id"]: c for c in run_safety_scenarios()}
    assert safety["concurrent-claim-single-winner"]["passed"]
    assert safety["malicious-other-customers-order"]["passed"]
    assert safety["failed-tool-unknown-order"]["passed"]
