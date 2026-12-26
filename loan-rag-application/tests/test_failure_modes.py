"""Failure-mode tests F01-F16: recovery, fallback, safety, escalation.

Each test injects a real failure (agent crash, provider outage, tampered
audit, denied tool, ...) and asserts the runtime recovers or fails
closed without losing state or re-running completed work.
"""
import base64
import hashlib
import hmac
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel, ConfigDict

from app.api import main
from app.api.main import service
from app.core.config import ModelSettings, ReliabilitySettings, SecuritySettings
from app.domain.models import LoanApplication
from app.infrastructure.database import (
    AuditRecord,
    OutboxRecord,
    SessionLocal,
    WorkflowRecord,
)
from app.infrastructure.model_gateway import (
    ModelGateway,
    ModelUnavailable,
    OpenAICompatibleProvider,
)
from app.infrastructure.reliability import CircuitBreaker, TransientError
from app.rag.service import LoanRagService, RagQueryIn
from app.runtime.security import RateLimiter
from app.runtime.tools import ToolContext, ToolDenied, ToolSpec, ToolTimeout


def headers(**overrides):
    data = {"X-Tenant-ID": "tenant-test", "X-User-ID": "reviewer-test",
            "X-Role": "reviewer"}
    data.update(overrides)
    return data


def application(**overrides):
    data = {
        "application_id": "app-fail-001", "applicant_name": "Taylor Example",
        "monthly_income": 8000, "monthly_obligations": 1800,
        "requested_loan_amount": 20000,
        "documents": ["identity.pdf", "income-paystub.pdf"],
        "document_text": "identity verified; recent income paystub",
    }
    data.update(overrides)
    return data


class CountingAgent:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def run(self, *args, **kwargs):
        self.calls += 1
        return self.inner.run(*args, **kwargs)


class FlakyPolicyAgent:
    """Fails `failures` times with `error`, then delegates."""

    def __init__(self, inner, failures, error):
        self.inner = inner
        self.failures = failures
        self.error = error
        self.calls = 0

    def run(self, *args, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.inner.run(*args, **kwargs)


def submit(client, key):
    response = client.post("/workflows", json=application(),
                           headers={**headers(), "Idempotency-Key": key})
    assert response.status_code == 202
    return response.json()["workflow_id"]


# F01: transient agent failure retries with backoff and completes.
def test_f01_transient_agent_failure_retries_and_completes(client, monkeypatch):
    flaky = FlakyPolicyAgent(service.policy, failures=2,
                             error=TransientError("provider timeout"))
    monkeypatch.setattr(service, "policy", flaky)
    workflow_id = submit(client, "f01")
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"
    checkpoints = client.get(f"/workflows/{workflow_id}/checkpoints",
                             headers=headers()).json()["checkpoints"]
    policy = next(c for c in checkpoints if c["step"] == "policy")
    assert policy["status"] == "completed"
    assert policy["attempt_count"] == 3  # 2 failures + success
    audit = client.get(f"/workflows/{workflow_id}/audit", headers=headers()).json()
    assert sum(1 for row in audit if row["action"] == "step.retry_scheduled") == 2


# F02: permanent failure checkpoints progress; recovery resumes without
# re-running completed steps.
def test_f02_permanent_failure_resume_skips_completed_steps(client, monkeypatch):
    counting_doc = CountingAgent(service.documents)
    monkeypatch.setattr(service, "documents", counting_doc)
    broken = FlakyPolicyAgent(service.policy, failures=99,
                              error=ValueError("bad policy config"))
    monkeypatch.setattr(service, "policy", broken)
    workflow_id = submit(client, "f02")
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "failed"
    assert status["failed_step"] == "policy"
    checkpoints = client.get(f"/workflows/{workflow_id}/checkpoints",
                             headers=headers()).json()["checkpoints"]
    by_step = {c["step"]: c["status"] for c in checkpoints}
    assert by_step["document"] == "completed"
    assert by_step["policy"] == "failed"
    # Human escalation task was created for the failure.
    tasks = client.get("/human-tasks", headers=headers()).json()
    assert any(t["workflow_id"] == workflow_id
               and t["task_type"] == "failure_intervention" for t in tasks)
    # Fix the agent and recover: document must not re-run.
    monkeypatch.setattr(service, "policy", broken.inner)
    recovered = client.post(f"/workflows/{workflow_id}/recover",
                            json={"reason": "fixed policy config"},
                            headers={**headers(), "Idempotency-Key": "recover-f02"})
    assert recovered.status_code == 202
    assert recovered.json()["recovery"]["from_step"] == "policy"
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"
    assert status["recovery_count"] == 1
    assert counting_doc.calls == 1


# F03: recovery is idempotent; key reuse with a different body conflicts.
def test_f03_recovery_idempotency_and_conflict(client, monkeypatch):
    broken = FlakyPolicyAgent(service.policy, failures=99, error=ValueError("x"))
    monkeypatch.setattr(service, "policy", broken)
    workflow_id = submit(client, "f03")
    monkeypatch.setattr(service, "policy", broken.inner)
    first = client.post(f"/workflows/{workflow_id}/recover",
                        json={"reason": "retry now"},
                        headers={**headers(), "Idempotency-Key": "rec-key"})
    assert first.status_code == 202 and first.json()["created"] is True
    replay = client.post(f"/workflows/{workflow_id}/recover",
                         json={"reason": "retry now"},
                         headers={**headers(), "Idempotency-Key": "rec-key"})
    assert replay.status_code == 202
    assert replay.json()["created"] is False
    assert replay.json()["recovery"]["replayed"] is True
    conflict = client.post(f"/workflows/{workflow_id}/recover",
                           json={"reason": "different body"},
                           headers={**headers(), "Idempotency-Key": "rec-key"})
    assert conflict.status_code == 409


# F04: dead-letter after attempt budget; forced recovery resets it.
def test_f04_dead_letter_requires_force(client, monkeypatch):
    monkeypatch.setattr(service, "settings",
                        replace(service.settings, workflow_max_attempts=1))
    broken = FlakyPolicyAgent(service.policy, failures=99, error=ValueError("x"))
    monkeypatch.setattr(service, "policy", broken)
    workflow_id = submit(client, "f04")
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "dead_letter"
    denied = client.post(f"/workflows/{workflow_id}/recover",
                         json={"reason": "try again"}, headers=headers())
    assert denied.status_code == 409
    monkeypatch.setattr(service, "policy", broken.inner)
    forced = client.post(f"/workflows/{workflow_id}/resume",
                         json={"reason": "root cause fixed", "force": True},
                         headers=headers())
    assert forced.status_code == 202
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"


# F05: crashed worker (stale processing) is reclaimed and resumed.
def test_f05_stale_processing_reclaimed(client):
    record, created = service.submit(
        LoanApplication.model_validate(application()),
        "tenant-test", "reviewer-test", "f05")
    assert created
    with SessionLocal.begin() as session:
        row = session.get(WorkflowRecord, record.id)
        row.status = "processing"
        row.updated_at = datetime.now(UTC) - timedelta(hours=1)
    response = client.post(
        "/admin/workflows/recover-stale",
        headers=headers(**{"X-Role": "administrator"}))
    assert response.status_code == 200
    assert any(item["workflow_id"] == record.id
               for item in response.json()["recovered"])
    status = client.get(f"/workflows/{record.id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"


# F06: from_step recovery invalidates that step and everything downstream.
def test_f06_from_step_invalidation_reruns_downstream(client, monkeypatch):
    counting_doc = CountingAgent(service.documents)
    monkeypatch.setattr(service, "documents", counting_doc)
    broken = FlakyPolicyAgent(service.policy, failures=99, error=ValueError("x"))
    monkeypatch.setattr(service, "policy", broken)
    workflow_id = submit(client, "f06")
    assert counting_doc.calls == 1
    monkeypatch.setattr(service, "policy", broken.inner)
    recovered = client.post(f"/workflows/{workflow_id}/recover",
                            json={"reason": "redo from document",
                                  "from_step": "document"},
                            headers=headers())
    assert recovered.status_code == 202
    assert counting_doc.calls == 2
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"


# -- model gateway failure modes -------------------------------------------
def make_gateway(monkeypatch, primary_transport, secondary_transport,
                 max_attempts=2, breaker_threshold=3):
    monkeypatch.setenv("PRIMARY_MODEL_API_KEY", "dummy-primary-value")
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy-openrouter-value")
    settings = ModelSettings(
        primary_base_url="https://primary.example/v1", primary_model="primary-model",
        openrouter_model="vendor/fallback-model",
        max_attempts_per_provider=max_attempts,
        retry_base_seconds=0, retry_max_seconds=0,
    )
    reliability = ReliabilitySettings(
        breaker_failure_threshold=breaker_threshold, breaker_reset_seconds=30)
    primary = OpenAICompatibleProvider(
        name="primary", base_url=settings.primary_base_url,
        model=settings.primary_model, credential_env="PRIMARY_MODEL_API_KEY",
        transport=primary_transport)
    secondary = OpenAICompatibleProvider(
        name="openrouter", base_url=settings.openrouter_base_url,
        model=settings.openrouter_model, credential_env="OPENROUTER_API_KEY",
        transport=secondary_transport)
    return ModelGateway(settings, reliability, primary=primary,
                        secondary=secondary, sleep=lambda _: None)


def ok_transport(text):
    def transport(url, headers_, payload, timeout):
        return 200, {}, {"choices": [{"message": {"content": text}}]}
    return transport


def status_transport(status, calls=None, retry_after=None):
    def transport(url, headers_, payload, timeout):
        if calls is not None:
            calls.append(url)
        response_headers = {"Retry-After": str(retry_after)} if retry_after else {}
        return status, response_headers, {"error": "upstream"}
    return transport


MESSAGES = [{"role": "user", "content": "summarise"}]


# F07: primary outage (503) fails over to OpenRouter secondary.
def test_f07_primary_outage_falls_back_to_openrouter(monkeypatch):
    seen = {}

    def secondary(url, headers_, payload, timeout):
        seen["url"] = url
        seen["model"] = payload["model"]
        seen["auth_present"] = headers_.get("Authorization", "").startswith("Bearer ")
        return 200, {}, {"choices": [{"message": {"content": "fallback answer"}}]}

    gateway = make_gateway(monkeypatch, status_transport(503), secondary)
    result = gateway.generate(MESSAGES)
    assert result.provider == "openrouter"
    assert result.fallback_used is True
    assert seen["url"].startswith("https://openrouter.ai/api/v1")
    assert seen["model"] == "vendor/fallback-model"
    assert seen["auth_present"] is True
    assert "dummy" not in result.text
    status = gateway.status()
    assert status["openrouter_secondary"]["configured"] is True
    assert "dummy" not in json.dumps(status)


# F08: primary 429 retries (honouring Retry-After) before failing over.
def test_f08_rate_limited_primary_retries_then_falls_back(monkeypatch):
    calls = []
    gateway = make_gateway(
        monkeypatch,
        status_transport(429, calls=calls, retry_after=0),
        ok_transport("secondary answer"), max_attempts=2)
    result = gateway.generate(MESSAGES)
    assert result.provider == "openrouter"
    assert len(calls) == 2  # retried once on primary
    assert [a["status"] for a in result.attempts] == [429, 429]


# F09: invalid request (400) does not fail over; both-down is unavailable.
def test_f09_bad_request_no_failover_and_both_down(monkeypatch):
    secondary_calls = []
    gateway = make_gateway(monkeypatch, status_transport(400),
                           status_transport(200, calls=secondary_calls))
    with pytest.raises(ModelUnavailable):
        gateway.generate(MESSAGES)
    assert secondary_calls == []

    gateway = make_gateway(monkeypatch, status_transport(503),
                           status_transport(502), max_attempts=1)
    with pytest.raises(ModelUnavailable):
        gateway.generate(MESSAGES)


# F10: circuit breaker opens, fails fast, half-opens after cooldown.
def test_f10_circuit_breaker_open_and_half_open(monkeypatch):
    gateway = make_gateway(monkeypatch, status_transport(503),
                           ok_transport("secondary"), max_attempts=1,
                           breaker_threshold=2)
    for _ in range(2):
        assert gateway.generate(MESSAGES).provider == "openrouter"
    result = gateway.generate(MESSAGES)
    assert result.provider == "openrouter"
    assert result.attempts[-1]["error"] == "CircuitOpenError"
    assert gateway.status()["primary"]["circuit_breaker"]["state"] == "open"

    clock = {"now": 1000.0}
    breaker = CircuitBreaker("test", failure_threshold=1, reset_seconds=10,
                             clock=lambda: clock["now"])
    with pytest.raises(ValueError):
        breaker.call(lambda: (_ for _ in ()).throw(ValueError("down")))
    assert breaker.state.value == "open"
    clock["now"] += 11
    assert breaker.state.value == "half_open"
    assert breaker.call(lambda: "recovered") == "recovered"
    assert breaker.state.value == "closed"


# F11: providers down -> extractive fallback; uncited model text rejected.
def test_f11_extractive_fallback_and_uncited_rejection(monkeypatch):
    calls = []
    gateway = make_gateway(monkeypatch, status_transport(503, calls=calls),
                           status_transport(503, calls=calls), max_attempts=1)
    rag = LoanRagService(gateway=gateway)
    result = rag.query(RagQueryIn(question="debt to income review threshold"),
                       tenant_id="demo-bank", role="reviewer")
    assert result["grounded"] is True
    assert result["generation"]["provider"] == "extractive_fallback"
    first_calls = len(calls)
    rag.query(RagQueryIn(question="debt to income review threshold"),
              tenant_id="demo-bank", role="reviewer")
    assert len(calls) > first_calls  # failure result was not cached

    uncited = make_gateway(monkeypatch, ok_transport("Trust me, approve it."),
                           ok_transport("also uncited"), max_attempts=1)
    rag = LoanRagService(gateway=uncited)
    result = rag.query(RagQueryIn(question="debt to income review threshold"),
                       tenant_id="demo-bank", role="reviewer")
    assert result["generation"]["provider"] == "extractive_fallback"
    assert "Trust me" not in result["answer"]


# F12: tool safety - unknown tool, role, schema spoofing, approval gate.
def test_f12_tool_safety_denials(client):
    context = ToolContext(tenant_id="tenant-test", agent="policy", role="agent",
                          workflow_id=None, idempotency_prefix="f12")
    with pytest.raises(ToolDenied):
        service.tools.execute("delete_everything", {}, context,
                              idempotency_key="f12-unknown")
    with pytest.raises(ToolDenied):  # tenant spoofing via extra field
        service.tools.execute(
            "policy_search",
            {"question": "debt to income", "tenant_id": "other-bank"},
            context, idempotency_key="f12-spoof")
    applicant = ToolContext(tenant_id="tenant-test", agent="policy",
                            role="applicant", idempotency_prefix="f12")
    with pytest.raises(ToolDenied):
        service.tools.execute("dti_calculator",
                              {"monthly_income": 8000, "monthly_obligations": 1},
                              applicant, idempotency_key="f12-role")
    with pytest.raises(ToolDenied):  # write tool without human approval
        service.tools.execute(
            "notify_reviewer",
            {"workflow_id": "wf-1", "message": "please review"},
            context, idempotency_key="f12-notify")
    # With approval it executes once; replay does not duplicate the outbox row.
    output = service.tools.execute(
        "notify_reviewer", {"workflow_id": "wf-1", "message": "please review"},
        context, idempotency_key="f12-notify-ok", approval_id="approval-1")
    assert output["queued"] is True
    service.tools.execute(
        "notify_reviewer", {"workflow_id": "wf-1", "message": "please review"},
        context, idempotency_key="f12-notify-ok", approval_id="approval-1")
    with SessionLocal() as session:
        rows = session.query(OutboxRecord).filter(
            OutboxRecord.event_type == "human.notification.requested").all()
    assert len(rows) == 1


# F13: tool timeout is contained and recorded.
def test_f13_tool_timeout(client):
    class SlowIn(BaseModel):
        model_config = ConfigDict(extra="forbid")

    def slow(payload, context):
        time.sleep(0.5)
        return {"done": True}

    service.tools.register(ToolSpec(
        name="slow_tool_for_test", description="slow", input_model=SlowIn,
        handler=slow, timeout_seconds=0.05))
    context = ToolContext(tenant_id="tenant-test", agent="policy", role="agent")
    with pytest.raises(ToolTimeout):
        service.tools.execute("slow_tool_for_test", {}, context,
                              idempotency_key="f13-slow")


# F14: audit hash chain detects tampering.
def test_f14_audit_tamper_detected(client):
    workflow_id = submit(client, "f14")
    verify = client.get(f"/workflows/{workflow_id}/audit/verify",
                        headers=headers()).json()
    assert verify["valid"] is True and verify["records"] > 5
    with SessionLocal.begin() as session:
        row = session.query(AuditRecord).filter(
            AuditRecord.workflow_id == workflow_id).first()
        row.details = {"tampered": True}
    verify = client.get(f"/workflows/{workflow_id}/audit/verify",
                        headers=headers()).json()
    assert verify["valid"] is False


# F15: human escalation priority/reasons, claim, and resolve-approve.
def test_f15_human_escalation_flow(client):
    response = client.post(
        "/workflows", json=application(monthly_obligations=5000),
        headers={**headers(), "Idempotency-Key": "f15"})
    workflow_id = response.json()["workflow_id"]
    tasks = client.get("/human-tasks?status=open", headers=headers()).json()
    task = next(t for t in tasks if t["workflow_id"] == workflow_id)
    assert task["priority"] == "high"
    assert "dti_above_demo_threshold" in task["reason_codes"]
    claimed = client.post(f"/human-tasks/{task['task_id']}/claim",
                          headers=headers())
    assert claimed.status_code == 200
    assert claimed.json()["status"] == "claimed"
    resolved = client.post(f"/human-tasks/{task['task_id']}/resolve",
                           json={"decision": "approve",
                                 "reason": "verified manually"},
                           headers=headers())
    assert resolved.status_code == 200
    status = client.get(f"/workflows/{workflow_id}", headers=headers()).json()
    assert status["status"] == "approved"
    # Tenant isolation: another tenant sees no tasks/checkpoints.
    other = headers(**{"X-Tenant-ID": "other-tenant"})
    assert client.get("/human-tasks", headers=other).json() == []
    assert client.get(f"/workflows/{workflow_id}/checkpoints",
                      headers=other).status_code == 404


# F16: JWT auth mode rejects tampered/expired tokens; rate limit trips.
def _jwt(payload, signing_value):
    def encode(data):
        raw = json.dumps(data, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    header = encode({"alg": "HS256", "typ": "JWT"})
    body = encode(payload)
    signature = hmac.new(signing_value.encode(), f"{header}.{body}".encode(),
                         hashlib.sha256).digest()
    return f"{header}.{body}." + base64.urlsafe_b64encode(signature).rstrip(b"=").decode()


def test_f16_jwt_auth_and_rate_limit(client, monkeypatch):
    signing_value = "dummy-jwt-signing-value"
    monkeypatch.setenv("AUTH_JWT_SECRET", signing_value)
    monkeypatch.setattr(main, "security_settings",
                        SecuritySettings(auth_mode="jwt"))
    token = _jwt({"sub": "user-1", "tenant_id": "tenant-test",
                  "role": "reviewer", "exp": time.time() + 600}, signing_value)
    ok = client.get("/human-tasks", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    tampered = token[:-2] + "xx"
    denied = client.get("/human-tasks",
                        headers={"Authorization": f"Bearer {tampered}"})
    assert denied.status_code == 401
    expired = _jwt({"sub": "user-1", "tenant_id": "tenant-test",
                    "role": "reviewer", "exp": time.time() - 10}, signing_value)
    assert client.get("/human-tasks",
                      headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    assert client.get("/human-tasks", headers=headers()).status_code == 401

    monkeypatch.setattr(main, "security_settings", SecuritySettings())
    monkeypatch.setattr(main, "rate_limiter", RateLimiter(2))
    assert client.get("/", headers=headers()).status_code == 200
    assert client.get("/", headers=headers()).status_code == 200
    assert client.get("/", headers=headers()).status_code == 429


def test_eval_gate_and_metrics(client):
    evals = client.get("/rag/evals", headers=headers()).json()
    assert evals["gate_passed"] is True
    for metric in ("recall_at_k", "citation_accuracy", "abstention_accuracy",
                   "injection_block_rate", "tenant_isolation", "role_filter"):
        assert evals["metrics"][metric] >= evals["thresholds"][metric]
    submit(client, "metrics-1")
    denied = client.get("/metrics", headers=headers())
    assert denied.status_code == 403
    metrics_text = client.get(
        "/metrics", headers=headers(**{"X-Role": "administrator"})).text
    assert "workflows_submitted_total" in metrics_text
    gateway = client.get("/admin/model-gateway",
                         headers=headers(**{"X-Role": "administrator"})).json()
    assert gateway["fallback_order"] == ["primary", "openrouter",
                                          "extractive_offline"]
    trace_workflow = submit(client, "trace-1")
    trace = client.get(f"/workflows/{trace_workflow}/trace",
                       headers=headers()).json()
    assert any(span["span"] == "step:policy" for span in trace["spans"])
    assert any(tool["tool"] == "policy_search"
               for tool in trace["tool_executions"])


def test_worker_sweep_processes_queued(client):
    from app.worker import sweep
    record, created = service.submit(
        LoanApplication.model_validate(application()),
        "tenant-test", "reviewer-test", "worker-1")
    assert created
    results = sweep(service, "worker-test")
    assert any(item["workflow_id"] == record.id for item in results)
    status = client.get(f"/workflows/{record.id}", headers=headers()).json()
    assert status["status"] == "pending_human_review"
