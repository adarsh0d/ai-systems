"""HTTP API for the loan RAG agent runtime.

Security: demo header identity locally, HS256 JWT when AUTH_MODE=jwt;
server-side RBAC per route; tenant isolation on every workflow/task
read; rate limiting, body-size cap, security headers, trace IDs.
Recovery: POST /workflows/{id}/recover (alias /resume-failed, and
/resume also accepts a recover body) resumes from checkpoints.
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Request,
)
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import DEMO_TENANT_ID, SecuritySettings
from app.domain.models import (
    BriefDecisionRequest,
    BriefEditRequest,
    LoanApplication,
    RecoverRequest,
    ReviewDecision,
)
from app.infrastructure.database import (
    HumanTaskRecord,
    OutboxRecord,
    SessionLocal,
    SpanRecord,
    ToolExecutionRecord,
    init_db,
)
from app.rag.service import RagDocumentIn, RagQueryIn
from app.runtime.audit import append_audit
from app.runtime.escalation import task_to_dict
from app.runtime.evals import run_eval_suite
from app.runtime.observability import log_event, metrics, new_trace_id, trace_id_var
from app.runtime.security import AuthError, RateLimiter, has_permission, verify_jwt
from app.services.workflow_service import (
    IdempotencyConflict,
    RecoveryNotAllowed,
    WorkflowService,
)

security_settings = SecuritySettings.from_env()
rate_limiter = RateLimiter(security_settings.rate_limit_per_minute)


@asynccontextmanager
async def lifespan(application: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Loan RAG Application",
    version="2.0.0",
    description="Production-grade agent runtime reference; not a lending decision system.",
    lifespan=lifespan,
)
service = WorkflowService()
rag = service.rag  # shared corpus + gateway with the workflow agents


@app.middleware("http")
async def runtime_middleware(request: Request, call_next):
    trace_id = request.headers.get("X-Trace-ID") or new_trace_id()
    trace_id_var.set(trace_id)
    started = time.monotonic()
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > security_settings.max_body_bytes:
        return JSONResponse(status_code=413,
                            content={"detail": "Request body too large."})
    if request.url.path not in {"/health/live", "/health/ready"}:
        bucket = request.headers.get("X-Tenant-ID", "anonymous")
        allowed, retry_after = rate_limiter.allow(f"{bucket}:{request.url.path}")
        if not allowed:
            metrics.inc("http_rate_limited_total")
            return JSONResponse(
                status_code=429, content={"detail": "Rate limit exceeded."},
                headers={"Retry-After": str(max(1, int(retry_after) + 1))})
    response = await call_next(request)
    duration = time.monotonic() - started
    route = request.scope.get("route")
    route_path = getattr(route, "path", request.url.path)
    metrics.inc("http_requests_total",
                {"method": request.method, "route": route_path,
                 "status": str(response.status_code)})
    metrics.observe_seconds("http_request_duration_seconds", duration,
                            {"route": route_path})
    response.headers["X-Trace-ID"] = trace_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    log_event("http.request", method=request.method, route=route_path,
              status=response.status_code, duration_ms=round(duration * 1000, 1))
    return response


def principal(
    request: Request,
    x_tenant_id: str = Header(default=DEMO_TENANT_ID),
    x_user_id: str = Header(default="demo-user"),
    x_role: str = Header(default="reviewer"),
):
    if security_settings.auth_mode == "jwt":
        authorization = request.headers.get("Authorization", "")
        if not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Bearer token required.")
        try:
            return verify_jwt(authorization[7:].strip(), security_settings)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
    # Local demo identity only. Set AUTH_MODE=jwt (or front with OIDC).
    return {"tenant_id": x_tenant_id, "user_id": x_user_id, "role": x_role}


def require(user: dict, permission: str) -> None:
    if not has_permission(user["role"], permission):
        raise HTTPException(
            status_code=403,
            detail=f"Role {user['role']} lacks permission {permission}.")


@app.get("/")
def root():
    return {"service": "loan-rag-application", "version": "2.0.0",
            "auth_mode": security_settings.auth_mode}


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    try:
        with SessionLocal() as session:
            session.execute(select(1))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
    gateway = rag.gateway.status()
    return {
        "status": "ready", "database": "reachable",
        "model_primary_configured": gateway["primary"]["configured"],
        "model_openrouter_configured": gateway["openrouter_secondary"]["configured"],
        "generation_fallback_order": gateway["fallback_order"],
    }


# -- workflows ------------------------------------------------------------
@app.post("/workflows", status_code=202)
def submit_workflow(application: LoanApplication,
                    background_tasks: BackgroundTasks,
                    idempotency_key: str = Header(alias="Idempotency-Key"),
                    user=Depends(principal)):
    require(user, "workflow:submit")
    try:
        record, created = service.submit(
            application, user["tenant_id"], user["user_id"], idempotency_key)
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if created:
        background_tasks.add_task(service.process, record.id, user["tenant_id"])
    return {"workflow_id": record.id, "status": record.status, "created": created}


@app.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str, user=Depends(principal)):
    require(user, "workflow:read")
    record = service.get(workflow_id, user["tenant_id"])
    if not record:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {
        "workflow_id": record.id,
        "application_id": record.application_id,
        "status": record.status,
        "attempt_count": record.attempt_count,
        "recovery_count": record.recovery_count,
        "failed_step": record.failed_step,
        "last_error_type": record.last_error_type,
        "result": record.result_payload,
    }


@app.get("/workflows/{workflow_id}/checkpoints")
def get_checkpoints(workflow_id: str, user=Depends(principal)):
    require(user, "audit:read")
    if not service.get(workflow_id, user["tenant_id"]):
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"workflow_id": workflow_id,
            "checkpoints": service.checkpoints(workflow_id, user["tenant_id"])}


def _recover(workflow_id: str, request_body: RecoverRequest,
             background_tasks: BackgroundTasks, user: dict,
             idempotency_key: str | None):
    require(user, "workflow:recover")
    try:
        record, info, created = service.recover(
            workflow_id, user["tenant_id"], user["user_id"],
            request_body, idempotency_key=idempotency_key)
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RecoveryNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not record:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if created:
        background_tasks.add_task(service.process, workflow_id, user["tenant_id"])
    return {"workflow_id": workflow_id, "status": record.status,
            "recovery": info, "created": created}


@app.post("/workflows/{workflow_id}/recover", status_code=202)
@app.post("/workflows/{workflow_id}/resume-failed", status_code=202)
def recover_workflow(workflow_id: str, background_tasks: BackgroundTasks,
                     request_body: RecoverRequest = Body(default=RecoverRequest()),
                     idempotency_key: str | None = Header(
                         default=None, alias="Idempotency-Key"),
                     user=Depends(principal)):
    """Resume a failed/stale/dead-letter workflow from its checkpoints."""
    return _recover(workflow_id, request_body, background_tasks, user,
                    idempotency_key)


@app.post("/workflows/{workflow_id}/resume")
def resume_workflow(workflow_id: str, background_tasks: BackgroundTasks,
                    body: dict = Body(...),
                    idempotency_key: str | None = Header(
                        default=None, alias="Idempotency-Key"),
                    user=Depends(principal)):
    """Human-review decision, or failure recovery if no decision is given.

    {"decision": "approve", "reason": "..."}  -> human review
    {"reason": "...", "from_step": "policy"} -> recover from checkpoints
    """
    if "decision" in body:
        require(user, "workflow:review")
        try:
            decision = ReviewDecision.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors())
        try:
            record = service.review(workflow_id, user["tenant_id"],
                                    user["user_id"], decision.decision,
                                    decision.reason)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        if not record:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return {"workflow_id": record.id, "status": record.status}
    try:
        recover_body = RecoverRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors())
    result = _recover(workflow_id, recover_body, background_tasks, user,
                      idempotency_key)
    return JSONResponse(status_code=202, content=result)


@app.get("/workflows/{workflow_id}/audit")
def get_audit(workflow_id: str, user=Depends(principal)):
    require(user, "audit:read")
    if not service.get(workflow_id, user["tenant_id"]):
        raise HTTPException(status_code=404, detail="Workflow not found")
    return [
        {"seq": item.seq, "actor_id": item.actor_id, "action": item.action,
         "details": item.details, "trace_id": item.trace_id,
         "record_hash": item.record_hash, "created_at": item.created_at}
        for item in service.audit(workflow_id, user["tenant_id"])
    ]


@app.get("/workflows/{workflow_id}/audit/verify")
def verify_audit(workflow_id: str, user=Depends(principal)):
    require(user, "audit:read")
    if not service.get(workflow_id, user["tenant_id"]):
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"workflow_id": workflow_id,
            **service.audit_verify(workflow_id, user["tenant_id"])}


@app.get("/workflows/{workflow_id}/trace")
def get_trace(workflow_id: str, user=Depends(principal)):
    require(user, "audit:read")
    if not service.get(workflow_id, user["tenant_id"]):
        raise HTTPException(status_code=404, detail="Workflow not found")
    with SessionLocal() as session:
        spans = session.execute(
            select(SpanRecord).where(
                SpanRecord.workflow_id == workflow_id,
                SpanRecord.tenant_id == user["tenant_id"],
            ).order_by(SpanRecord.created_at)
        ).scalars().all()
        tools = session.execute(
            select(ToolExecutionRecord).where(
                ToolExecutionRecord.workflow_id == workflow_id,
                ToolExecutionRecord.tenant_id == user["tenant_id"],
            ).order_by(ToolExecutionRecord.created_at)
        ).scalars().all()
        return {
            "workflow_id": workflow_id,
            "spans": [{"span": s.span_name, "status": s.status,
                       "trace_id": s.trace_id, "duration_ms": s.duration_ms,
                       "attributes": s.attributes} for s in spans],
            "tool_executions": [
                {"tool": t.tool_name, "agent": t.agent, "status": t.status,
                 "side_effect": t.side_effect, "duration_ms": t.duration_ms,
                 "error_type": t.error_type} for t in tools],
        }



# -- Loan Review Copilot dashboard -----------------------------------------
_DASHBOARD_HTML = Path(__file__).parent / "static" / "dashboard.html"


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    """Flagged file, cited brief, checklist, approve/edit/reject.

    The page itself is static; every data call goes through the
    authenticated, tenant-scoped API below."""
    return HTMLResponse(_DASHBOARD_HTML.read_text(encoding="utf-8"))


@app.get("/workflows/{workflow_id}/copilot")
def get_copilot(workflow_id: str, user=Depends(principal)):
    require(user, "workflow:read")
    result = service.get_copilot(workflow_id, user["tenant_id"])
    if not result:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return result


@app.post("/workflows/{workflow_id}/brief/decision")
def decide_brief(workflow_id: str, body: BriefDecisionRequest,
                 user=Depends(principal)):
    """Approve/reject the exact brief version; stale version -> 409."""
    require(user, "workflow:review")
    try:
        result = service.decide_brief(
            workflow_id, user["tenant_id"], user["user_id"],
            body.decision, body.brief_version, body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return result


@app.put("/workflows/{workflow_id}/brief")
def edit_brief(workflow_id: str, body: BriefEditRequest,
               user=Depends(principal)):
    """Edit the brief; new version, prior approval invalidated."""
    require(user, "workflow:review")
    try:
        result = service.edit_brief(
            workflow_id, user["tenant_id"], user["user_id"],
            body.brief_version, body.claims, body.risks,
            body.recommended_next_step)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return result


# -- human escalation -------------------------------------------------------
@app.get("/human-tasks")
def list_human_tasks(status: str | None = None, user=Depends(principal)):
    require(user, "human_task:read")
    with SessionLocal() as session:
        query = select(HumanTaskRecord).where(
            HumanTaskRecord.tenant_id == user["tenant_id"])
        if status:
            query = query.where(HumanTaskRecord.status == status)
        tasks = session.execute(
            query.order_by(HumanTaskRecord.created_at)).scalars().all()
        return [task_to_dict(task) for task in tasks]


@app.post("/human-tasks/{task_id}/claim")
def claim_human_task(task_id: str, user=Depends(principal)):
    require(user, "human_task:resolve")
    with SessionLocal.begin() as session:
        task = session.execute(
            select(HumanTaskRecord).where(
                HumanTaskRecord.id == task_id,
                HumanTaskRecord.tenant_id == user["tenant_id"],
            )
        ).scalar_one_or_none()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status not in {"open", "claimed"}:
            raise HTTPException(status_code=409, detail="Task is not open.")
        if task.status == "claimed" and task.assignee_id != user["user_id"]:
            raise HTTPException(status_code=409,
                                detail="Task already claimed by another reviewer.")
        task.status = "claimed"
        task.assignee_id = user["user_id"]
        task.updated_at = datetime.now(UTC)
        append_audit(session, task.workflow_id, user["tenant_id"],
                     user["user_id"], "human_task.claimed", {"task_id": task.id})
        return task_to_dict(task)


@app.post("/human-tasks/{task_id}/resolve")
def resolve_human_task(task_id: str, background_tasks: BackgroundTasks,
                       body: dict = Body(...), user=Depends(principal)):
    """Resolve with decision approve|reject|request_information|retry.

    approve/reject/request_information drive the workflow review;
    retry force-recovers a failed/dead-letter workflow from checkpoints.
    """
    require(user, "human_task:resolve")
    decision = body.get("decision")
    reason = body.get("reason", "resolved by reviewer")
    if decision not in {"approve", "reject", "request_information", "retry"}:
        raise HTTPException(status_code=422, detail="Unsupported decision.")
    with SessionLocal() as session:
        task = session.execute(
            select(HumanTaskRecord).where(
                HumanTaskRecord.id == task_id,
                HumanTaskRecord.tenant_id == user["tenant_id"],
            )
        ).scalar_one_or_none()
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        workflow_id, task_status = task.workflow_id, task.status
    if task_status not in {"open", "claimed"}:
        raise HTTPException(status_code=409, detail="Task is not open.")
    if decision == "retry":
        result = _recover(
            workflow_id,
            RecoverRequest(reason=str(reason), force=True),
            background_tasks, user, idempotency_key=None)
    else:
        try:
            record = service.review(workflow_id, user["tenant_id"],
                                    user["user_id"], decision, str(reason))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        if not record:
            raise HTTPException(status_code=404, detail="Workflow not found")
        result = {"workflow_id": workflow_id, "status": record.status}
    with SessionLocal.begin() as session:
        task = session.get(HumanTaskRecord, task_id)
        if task and task.status in {"open", "claimed"}:
            task.status = "resolved"
            task.resolution = decision
            task.resolution_reason = str(reason)
            task.assignee_id = task.assignee_id or user["user_id"]
            task.resolved_at = datetime.now(UTC)
            task.updated_at = datetime.now(UTC)
            append_audit(session, workflow_id, user["tenant_id"],
                         user["user_id"], "human_task.resolved",
                         {"task_id": task_id, "decision": decision})
    return {"task_id": task_id, "resolution": decision, **result}


# -- RAG --------------------------------------------------------------------
@app.post("/rag/documents", status_code=201)
def ingest_document(document: RagDocumentIn, user=Depends(principal)):
    require(user, "rag:ingest")
    return rag.ingest(document, tenant_id=user["tenant_id"])


@app.post("/rag/query")
def query_rag(query: RagQueryIn, user=Depends(principal)):
    require(user, "rag:query")
    return rag.query(query, tenant_id=user["tenant_id"], role=user["role"])


@app.get("/rag/evals")
def rag_evals(user=Depends(principal)):
    require(user, "rag:evals")
    return run_eval_suite(rag, tenant_id=user["tenant_id"])


# -- admin / operations -------------------------------------------------------
@app.get("/admin/model-gateway")
def model_gateway_status(user=Depends(principal)):
    require(user, "admin:model")
    return rag.gateway.status()


@app.get("/admin/tools")
def list_tools(user=Depends(principal)):
    require(user, "admin:tools")
    return {"tools": service.tools.describe()}


@app.post("/admin/workflows/recover-stale")
def recover_stale(background_tasks: BackgroundTasks, user=Depends(principal)):
    require(user, "admin:recover")
    recovered = service.recover_stale(tenant_id=user["tenant_id"],
                                      actor_id=user["user_id"])
    for item in recovered:
        background_tasks.add_task(service.process, item["workflow_id"],
                                  item["tenant_id"])
    return {"recovered": recovered}


@app.post("/admin/evals/run")
def run_evals(user=Depends(principal)):
    require(user, "admin:evals")
    return run_eval_suite(rag, tenant_id=user["tenant_id"])


@app.get("/admin/outbox")
def outbox_status(user=Depends(principal)):
    require(user, "admin:outbox")
    with SessionLocal() as session:
        events = session.execute(
            select(OutboxRecord).order_by(OutboxRecord.created_at)).scalars().all()
        return [{"id": e.id, "workflow_id": e.workflow_id,
                 "event_type": e.event_type, "status": e.status} for e in events]


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics(user=Depends(principal)):
    require(user, "admin:metrics")
    return PlainTextResponse(metrics.prometheus_text(),
                             media_type="text/plain; version=0.0.4")
