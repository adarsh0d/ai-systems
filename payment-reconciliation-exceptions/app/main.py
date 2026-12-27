"""FastAPI surface. Demo identity headers locally; tenant from auth context,
never from the payload. Swap for JWT/OIDC in production (see docs)."""
from __future__ import annotations
import os, time, uuid
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from .models import ApproveRequest, IngestBatch
from .service import STORE, approve, dashboard, explain_exception, ingest, run_evals

app = FastAPI(title="Payment Reconciliation Exceptions")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

@app.middleware("http")
async def trace(request: Request, call_next):
    start, tid = time.time(), uuid.uuid4().hex[:12]
    resp = await call_next(request)
    resp.headers["x-trace-id"] = tid
    resp.headers["x-latency-ms"] = str(round((time.time() - start) * 1000, 1))
    return resp

def principal(x_tenant: str, x_user: str, x_role: str) -> tuple[str, str, str]:
    if x_role not in {"viewer", "operator", "reviewer", "admin"}:
        raise HTTPException(403, "unknown role")
    return x_tenant, x_user, x_role

@app.get("/", response_class=HTMLResponse)
def home():
    return FRONTEND.read_text() if FRONTEND.exists() else "<h1>Reconciliation</h1>"

@app.get("/healthz")
def healthz():
    return {"ok": True, "model_configured": bool(os.getenv("MODEL_API_KEY")),
            "openrouter_configured": bool(os.getenv("OPENROUTER_API_KEY"))}

@app.post("/ingest")
def ingest_batch(batch: IngestBatch, idempotency_key: str = Header(...),
                 x_tenant: str = Header("acme"), x_user: str = Header("ops@acme.example"),
                 x_role: str = Header("operator")):
    tid, _, role = principal(x_tenant, x_user, x_role)
    if role == "viewer":
        raise HTTPException(403, "viewer cannot ingest")
    try:
        return ingest(tid, batch, idempotency_key)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e

@app.get("/dashboard")
def get_dashboard(x_tenant: str = Header("acme"), x_user: str = Header("ops@acme.example"),
                  x_role: str = Header("operator")):
    tid, _, _ = principal(x_tenant, x_user, x_role)
    return dashboard(tid)

@app.post("/exceptions/{exception_id}/explain")
def explain_ep(exception_id: str, x_tenant: str = Header("acme"),
               x_user: str = Header("ops@acme.example"), x_role: str = Header("operator")):
    tid, _, _ = principal(x_tenant, x_user, x_role)
    out = explain_exception(tid, exception_id)  # cross-tenant id simply not found
    if out is None:
        raise HTTPException(404, "exception not found")
    return out

@app.post("/exceptions/{exception_id}/approve")
def approve_ep(exception_id: str, body: ApproveRequest,
               idempotency_key: str = Header(...),
               x_tenant: str = Header("acme"), x_user: str = Header("fin@acme.example"),
               x_role: str = Header("reviewer")):
    tid, user, role = principal(x_tenant, x_user, x_role)
    if role not in {"reviewer", "admin"}:
        raise HTTPException(403, "only reviewer/admin can approve adjustments")
    try:
        out = approve(tid, exception_id, body.exception_version, body.decision,
                      idempotency_key, user)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if out is None:
        raise HTTPException(404, "exception not found")
    return out

@app.get("/evals")
def evals():
    return run_evals()

@app.get("/metrics")
def metrics(x_tenant: str = Header("acme"), x_role: str = Header("admin")):
    if x_role != "admin":
        raise HTTPException(403, "admin only")
    t = STORE.tenant(x_tenant)
    return {"audit_events": len(t["audit"]), "adjustments": len(t["adjustments"]),
            "exceptions": len(t["exceptions"])}
