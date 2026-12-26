"""FastAPI service exposing the reference pipeline.

Run:  uvicorn app:app --reload
Demo users (local only): operator@insurer-a / admin@insurer-a, any password
is rejected — log in with the demo password from .env.example (DEMO_PASSWORD).
Identity and tenant come from the signed session token, never the request
body: a client-supplied tenant_id is rejected with 422.
"""

from __future__ import annotations

import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from fde_framework.boundaries import BoundaryError, Principal, Role, issue_token, verify_token
from fde_framework.pipeline import ClaimPipeline, decomposition, outcome

SECRET = os.getenv("SESSION_SECRET", "local-dev-secret-change-me")
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "demo-password")
DEMO_USERS = {
    "operator@insurer-a": Principal("op-1", "insurer-a", Role.OPERATOR),
    "admin@insurer-a": Principal("admin-1", "insurer-a", Role.ADMIN),
    "viewer@insurer-a": Principal("view-1", "insurer-a", Role.VIEWER),
    "operator@insurer-b": Principal("op-2", "insurer-b", Role.OPERATOR),
}

app = FastAPI(title="FDE AI Problem Framework — reference service")
pipeline = ClaimPipeline()


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # tenant_id in body -> 422
    case_id: str
    document_text: str
    name_on_id: str
    has_invoice: bool = True


class PayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: float


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    system_decision: str
    human_decision: str
    reason: str


def principal(authorization: str | None) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    try:
        return verify_token(authorization.removeprefix("Bearer "), SECRET)
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "extractor": "model" if os.getenv("LLM_MODEL") else "demo-offline"}


@app.post("/auth/login")
def login(body: LoginRequest) -> dict:
    user = DEMO_USERS.get(body.email)
    if user is None or body.password != DEMO_PASSWORD:
        raise HTTPException(401, "invalid credentials")
    return {"token": issue_token(user, SECRET), "tenant_id": user.tenant_id, "role": user.role.value}


@app.get("/framework")
def framework() -> dict:
    """Steps 1-2 as data: the outcome and the decomposition, validated."""
    return {
        "outcome": {
            "owner": outcome().workflow_owner,
            "automated_work": outcome().automated_work,
            "metric": outcome().metric.name,
            "baseline": outcome().metric.baseline,
            "target": outcome().metric.target,
        },
        "decomposition": decomposition().summary(),
        "decomposition_problems": decomposition().validate(),
        "checklist_ready": pipeline.checklist().ready(),
    }


@app.post("/claims")
def create_claim(body: ClaimRequest, authorization: str | None = Header(None)) -> dict:
    user = principal(authorization)
    try:
        return pipeline.process(user, body.case_id, body.document_text,
                                name_on_id=body.name_on_id, has_invoice=body.has_invoice)
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.get("/claims/{case_id}")
def get_claim(case_id: str, authorization: str | None = Header(None)) -> dict:
    user = principal(authorization)
    try:
        return pipeline.store.get(user, case_id)  # other tenant -> 404
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post("/claims/{case_id}/approve-payment")
def approve_payment(case_id: str, body: PayRequest,
                    authorization: str | None = Header(None)) -> dict:
    user = principal(authorization)
    try:
        pipeline.store.get(user, case_id)
        digest = pipeline.gateway.approve(
            "pay_claim", {"case_id": case_id, "amount": body.amount}, user)
        return {"approval": digest}
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@app.post("/claims/{case_id}/pay")
def pay_claim(case_id: str, body: PayRequest,
              authorization: str | None = Header(None)) -> dict:
    user = principal(authorization)
    try:
        return pipeline.pay(user, case_id, body.amount)
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/claims/{case_id}/feedback")
def feedback(case_id: str, body: FeedbackRequest,
             authorization: str | None = Header(None)) -> dict:
    user = principal(authorization)
    try:
        pipeline.store.get(user, case_id)
    except BoundaryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    pipeline.record_feedback(case_id, body.system_decision, body.human_decision, body.reason)
    return {"override_rate": pipeline.feedback.override_rate}


@app.get("/evals")
def evals() -> dict:
    report = pipeline.golden_evals()
    return {"summary": report.summary(), "passed": report.passed, "failed": report.failed}


@app.get("/metrics")
def metrics() -> dict:
    return pipeline.tracer.summary()
