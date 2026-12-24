"""Tests for the support flow end to end: logged-in identity, order
lookup + isolation, structured memory with a changed choice, get_order
tool calling, human approval before a replacement is saved, traces with
tools used, fallback + human handoff, and eval coverage."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import main
from app.evals import load_golden, run_evals
from app.memory import Conversation
from app.tools import execute_tool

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
def clean_state():
    main.reset_state()
    yield
    main.reset_state()


def chat(message, session="s1", headers=None, **kw):
    return client.post("/chat/stream", headers=headers or {},
                       json={"session_id": session, "message": message, **kw})


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines()
            if line.startswith("data: ")]


def reply_text(response):
    return "".join(e["text"] for e in events(response) if e["type"] == "token")


def done_event(response):
    return [e for e in events(response) if e["type"] == "done"][0]


# ------------------------------------------------------------------ identity
def test_login_header_identity_takes_precedence():
    # Header alone (no body customer_id) is the logged-in identity.
    body = {k: v for k, v in CASE.items() if k != "customer_id"}
    r = client.post("/cases", json=body,
                    headers={"X-Customer-Id": "cust-adarsh"})
    assert r.status_code == 201
    assert r.json()["customer_id"] == "cust-adarsh"
    # Header disagreeing with the body claim is rejected, not merged.
    r = client.post("/cases", json=CASE,
                    headers={"X-Customer-Id": "cust-priya"})
    assert r.status_code == 403
    # Chat: header identity that does not own the case is blocked.
    r = chat("Hello", headers={"X-Customer-Id": "cust-priya"})
    assert r.status_code == 403


def test_order_lookup_stops_ingestion_on_mismatch():
    # Another customer's order.
    r = client.post("/cases", json={**CASE, "order_id": "2210"})
    assert r.status_code == 403
    # Unknown order.
    r = client.post("/cases", json={**CASE, "order_id": "9999"})
    assert r.status_code == 404
    assert len(main.cases.list()) == 0
    # Own order verifies, and the lookup endpoint enforces isolation too.
    r = client.post("/cases", json=CASE)
    assert r.status_code == 201 and r.json()["order_verified"] is True
    ok = client.get("/orders/1042", headers={"X-Customer-Id": "cust-adarsh"})
    assert ok.status_code == 200 and ok.json()["status"] == "delivered"
    assert client.get("/orders/1042",
                      headers={"X-Customer-Id": "cust-priya"}
                      ).status_code == 403


# --------------------------------------------------------- structured memory
def test_structured_choice_change_replaces_old_choice():
    conv = Conversation("choice")
    conv.add("user", "My order number is 1042. The issue is left earbud "
                     "is not working. I want a replacement.")
    assert conv.structured_memory == {
        "order_id": "1042", "issue": "left earbud is not working",
        "choice": "replacement"}
    conv.add("user", "Actually, I want a refund instead.")
    assert conv.structured_memory["choice"] == "refund"
    assert "wants a refund" in conv.summary
    assert "wants a replacement" not in conv.summary  # replaced, not piled up
    # Prompt is rules + known facts + recent chat.
    prompt = conv.prompt_messages()
    assert prompt[0]["role"] == "system"
    assert "Rules:" in prompt[0]["content"]
    assert "Known about the customer:" in prompt[0]["content"]
    assert prompt[-1]["content"].startswith("Actually")


def test_choice_change_in_chat_moves_case_and_approval():
    client.post("/cases", json=CASE)
    pending = client.get("/approvals/pending").json()["approvals"]
    assert len(pending) == 1 and pending[0]["action"] == "replacement"
    r = chat("Actually, I want a refund instead.", customer_id="cust-adarsh")
    assert "refund" in reply_text(r)
    case = client.get("/cases/case-1042",
                      params={"customer_id": "cust-adarsh"}).json()
    assert case["requested_resolution"] == "refund"
    assert case["approval_status"] == "pending"
    pending = client.get("/approvals/pending").json()["approvals"]
    assert [a["action"] for a in pending] == ["refund"]  # old superseded
    mem = client.get("/sessions/s1/memory").json()
    assert mem["structured_memory"]["choice"] == "refund"


# ---------------------------------------------------------------- tool calls
def test_get_order_tool_success_and_trace_tools_used():
    client.post("/cases", json=CASE)
    r = chat("Can you check my order status?", customer_id="cust-adarsh")
    assert r.status_code == 200
    text = reply_text(r)
    assert "1042" in text and "delivered" in text
    done = done_event(r)
    assert done["tools_used"] == [{"name": "get_order", "order_id": "1042",
                                   "status": "ok"}]
    trace = client.get(f"/traces/{done['trace']['trace_id']}").json()
    assert trace["tools_used"] == done["tools_used"]
    assert trace["latency_ms"] > 0 and "cost_usd_est" in trace
    assert client.get("/metrics").json()["tool_calls_total"] == 1
    # Streamed reply was saved to memory after streaming.
    turns = client.get("/sessions/s1/memory").json()["recent_turns"]
    assert turns[-1]["role"] == "assistant" and "delivered" in turns[-1]["content"]


def test_get_order_tool_ownership_block():
    # Unit: our code checks the model's request before running it.
    blocked = execute_tool({"name": "get_order",
                            "arguments": {"order_id": "2210"}}, "cust-adarsh")
    assert blocked["status"] == "blocked"
    assert "product" not in blocked["result"]  # nothing leaks
    assert execute_tool({"name": "get_order",
                         "arguments": {"order_id": "1042"}},
                        "cust-adarsh")["status"] == "ok"
    assert execute_tool({"name": "delete_order", "arguments": {}},
                        "cust-adarsh")["status"] == "error"
    # API: model asks for another customer's order, code blocks it.
    client.post("/cases", json=CASE)
    r = chat("Can you check order 2210 status?", customer_id="cust-adarsh")
    assert r.status_code == 200
    assert "does not belong" in reply_text(r)
    assert done_event(r)["tools_used"][0]["status"] == "blocked"
    assert client.get("/metrics").json()["tool_calls_blocked"] == 1


# ------------------------------------------------------------------ approval
def test_approval_pending_then_approved_saves_request():
    r = client.post("/cases", json=CASE)
    body = r.json()
    # Ingestion opens a pending approval; nothing is saved yet.
    assert body["approval_status"] == "pending"
    assert body["saved_request_id"] is None
    approval_id = body["approval_id"]
    assert main.approvals.saved_requests == []
    # A person approves -> the replacement request is saved.
    decided = client.post(f"/approvals/{approval_id}/approve",
                          json={"approver": "support-lead"})
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["request_saved"] is True
    saved_id = decided.json()["saved_request_id"]
    assert len(main.approvals.saved_requests) == 1
    assert main.approvals.saved_requests[0]["request_id"] == saved_id
    assert main.approvals.saved_requests[0]["action"] == "replacement"
    case = client.get("/cases/case-1042",
                      params={"customer_id": "cust-adarsh"}).json()
    assert case["approval_status"] == "approved"
    assert case["saved_request_id"] == saved_id
    # Approving again is idempotent: same saved request, no duplicate.
    again = client.post(f"/approvals/{approval_id}/approve",
                        json={"approver": "support-lead"})
    assert again.json()["saved_request_id"] == saved_id
    assert len(main.approvals.saved_requests) == 1
    # Rejecting after approval is a conflict.
    assert client.post(f"/approvals/{approval_id}/reject",
                       json={"approver": "support-lead"}).status_code == 409


def test_approval_rejected_saves_nothing():
    body = client.post("/cases", json=CASE).json()
    decided = client.post(f"/approvals/{body['approval_id']}/reject",
                          json={"approver": "support-lead"})
    assert decided.json()["status"] == "rejected"
    assert decided.json()["request_saved"] is False
    assert main.approvals.saved_requests == []  # not executed
    case = client.get("/cases/case-1042",
                      params={"customer_id": "cust-adarsh"}).json()
    assert case["approval_status"] == "rejected"
    assert case["saved_request_id"] is None
    assert client.post("/approvals/nope/approve",
                       json={"approver": "x"}).status_code == 404


# ------------------------------------------------------------- fallback path
def test_fallback_backup_message_and_human_handoff(monkeypatch):
    client.post("/cases", json=CASE)

    async def boom(messages):
        raise RuntimeError("model down")
        yield  # pragma: no cover
    monkeypatch.setattr(main, "stream_reply", boom)
    r = chat("Hello, I need help", customer_id="cust-adarsh")
    assert r.status_code == 200
    text = reply_text(r)
    assert "hit a problem" in text
    assert "support person" in text and "take over" in text
    done = done_event(r)
    assert done["fallback"] is True and done["human_handoff"] is True
    assert done["handoff_id"]
    trace = client.get("/traces").json()["traces"][0]
    assert trace["status"] == "fallback" and trace["human_handoff"] is True
    assert "model down" in trace["error"]
    handoffs = client.get("/handoffs").json()["handoffs"]
    assert len(handoffs) == 1
    assert handoffs[0]["case_id"] == "case-1042"
    assert handoffs[0]["status"] == "waiting_for_person"
    assert client.get("/metrics").json()["human_handoffs"] == 1


# --------------------------------------------------------------- live demo
def test_live_demo_order_1042_remembered_approved_saved():
    headers = {"X-Customer-Id": "cust-adarsh",
               "Idempotency-Key": "demo-case-1042"}
    body = {k: v for k, v in CASE.items() if k != "customer_id"}
    r = client.post("/cases", json=body, headers=headers)
    assert r.status_code == 201
    chat("Hi, my name is Adarsh. My order number is 1042. I ordered "
         "wireless headphones, paid $129. The issue is left earbud is "
         "not working. I want a replacement.", headers=headers)
    for i in range(10):  # long chat: early turns fold into summary
        chat(f"Question {i} about warranty and delivery options.",
             headers=headers)
    r = chat("What is my order and my issue?", headers=headers)
    text = reply_text(r)
    assert "1042" in text and "left earbud" in text and "replacement" in text
    # Replacement is pending a person; approve it and it is saved.
    pending = client.get("/approvals/pending").json()["approvals"]
    assert len(pending) == 1
    decided = client.post(f"/approvals/{pending[0]['approval_id']}/approve",
                          json={"approver": "support-lead"})
    assert decided.json()["request_saved"] is True
    case = client.get("/cases/case-1042", headers=headers).json()
    assert case["approval_status"] == "approved"
    assert case["saved_request_id"] == decided.json()["saved_request_id"]


# --------------------------------------------------------------------- evals
def test_eval_coverage_changed_choice_and_tool_use():
    golden = load_golden()
    ids = {c["id"] for c in golden["cases"]}
    assert "changed-choice-replacement-to-refund" in ids
    assert "tool-use-order-lookup" in ids
    report = asyncio.run(run_evals())
    assert report["passed"] is True and report["release_gate"] == "pass"
    by_id = {r["id"]: r for r in report["results"]}
    changed = by_id["changed-choice-replacement-to-refund"]
    assert changed["turns_folded_into_summary"] > 0  # long chat
    assert changed["forbidden_facts_present"] == []
    assert "wants a refund" in changed["summary_facts_matched"]
    tool = by_id["tool-use-order-lookup"]
    assert tool["tools_expected_matched"] == ["get_order"]
    assert tool["tools_used"][0]["status"] == "ok"
