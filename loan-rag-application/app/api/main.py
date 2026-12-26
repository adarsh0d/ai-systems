from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Header, HTTPException, BackgroundTasks
from sqlalchemy import select

from app.core.config import DEMO_TENANT_ID
from app.domain.models import LoanApplication, ReviewDecision
from app.infrastructure.database import init_db, SessionLocal, OutboxRecord
from app.services.workflow_service import WorkflowService, IdempotencyConflict
from app.rag.service import LoanRagService, RagDocumentIn, RagQueryIn


@asynccontextmanager
async def lifespan(application: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Loan RAG Application",
    version="1.0.0",
    description="Educational reference implementation; not a lending decision system.",
    lifespan=lifespan,
)
service = WorkflowService()
rag = LoanRagService()


def principal(
    x_tenant_id: str = Header(default=DEMO_TENANT_ID),
    x_user_id: str = Header(default="demo-user"),
    x_role: str = Header(default="reviewer"),
):
    # Local demo identity only. Replace with OIDC/JWT-verified claims in production.
    return {"tenant_id": x_tenant_id, "user_id": x_user_id, "role": x_role}


@app.get("/")
def root():
    return {"service": "loan-rag-application", "version": "1.0.0"}


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    try:
        with SessionLocal() as session:
            session.execute(select(1))
        return {"status": "ready", "database": "reachable"}
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")


@app.post("/workflows", status_code=202)
def submit_workflow(
    application: LoanApplication,
    background_tasks: BackgroundTasks,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    user=Depends(principal),
):
    try:
        record, created = service.submit(
            application, user["tenant_id"], user["user_id"], idempotency_key
        )
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if created:
        background_tasks.add_task(
            service.process, record.id, user["tenant_id"]
        )
    return {"workflow_id": record.id, "status": record.status, "created": created}


@app.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str, user=Depends(principal)):
    record = service.get(workflow_id, user["tenant_id"])
    if not record:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {
        "workflow_id": record.id,
        "application_id": record.application_id,
        "status": record.status,
        "result": record.result_payload,
    }


@app.post("/workflows/{workflow_id}/resume")
def submit_review(workflow_id: str, decision: ReviewDecision, user=Depends(principal)):
    if user["role"] not in {"reviewer", "administrator"}:
        raise HTTPException(status_code=403, detail="Reviewer role required")
    try:
        record = service.review(
            workflow_id, user["tenant_id"], user["user_id"],
            decision.decision, decision.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not record:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"workflow_id": record.id, "status": record.status}


@app.get("/workflows/{workflow_id}/audit")
def get_audit(workflow_id: str, user=Depends(principal)):
    record = service.get(workflow_id, user["tenant_id"])
    if not record:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return [
        {"actor_id": item.actor_id, "action": item.action,
         "details": item.details, "created_at": item.created_at}
        for item in service.audit(workflow_id, user["tenant_id"])
    ]


@app.post("/rag/documents", status_code=201)
def ingest_document(document: RagDocumentIn, user=Depends(principal)):
    if user["role"] not in {"reviewer", "administrator"}:
        raise HTTPException(status_code=403, detail="Reviewer role required")
    return rag.ingest(document, tenant_id=user["tenant_id"])


@app.post("/rag/query")
def query_rag(query: RagQueryIn, user=Depends(principal)):
    return rag.query(query, tenant_id=user["tenant_id"], role=user["role"])


@app.get("/rag/evals")
def rag_evals(user=Depends(principal)):
    return rag.evaluate()


@app.get("/admin/outbox")
def outbox_status(user=Depends(principal)):
    if user["role"] != "administrator":
        raise HTTPException(status_code=403, detail="Administrator role required")
    with SessionLocal() as session:
        events = session.execute(select(OutboxRecord)).scalars().all()
        return [{"id": e.id, "workflow_id": e.workflow_id, "status": e.status} for e in events]
