"""Day 1-2 vertical slice: multi-tenant foundation + session-guarded account.

Security invariants (tested in backend/tests/test_api.py):
1. tenant_id is taken ONLY from the verified session token, never from
   request bodies, query params, or headers supplied by the client.
2. Every case/audit query is scoped by tenant_id; a cross-tenant id is
   indistinguishable from a missing one (404), so existence does not leak.
3. RBAC: viewer = read-only, operator = create/update, admin = + delete + audit.
4. No model is configured on Day 1; the LLM gateway says so (501) instead
   of faking a response.
"""

import json
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .cache import cache
from .config import settings
from .db import (AuditLog, Base, Case, LoanApplication, LoanDocument, LoanReview,
                 RevokedSession, SessionLocal, Tenant, User, engine)
from .loan_checker import REQUIRED_DOCS, checksum, cross_check, extract_fields, ExtractedFields
from .schemas import (AuditOut, CaseCreate, CaseOut, CaseUpdate, LlmChatRequest,
                      LoanApplicationCreate, LoanDocumentIngest, LoanReviewDecision,
                      LoginRequest)
from .security import TokenError, hash_password, issue_token, verify_password, verify_token

@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="Enterprise AI Operations Platform API", version="0.3.0-loan-checker", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _error_body(request: Request, code: str, message: str, details=None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(request.state, "request_id", ""),
            "details": details,
        }
    }


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.status, content=_error_body(request, exc.code, exc.message)
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    details = [
        {"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=_error_body(request, "validation_error", "Request validation failed", details),
    )


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request.state.request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    response = await call_next(request)
    response.headers["x-request-id"] = request.state.request_id
    return response


# ---------------------------------------------------------------- seeding
DEMO_TENANTS = [("tenant-acme", "Acme Operations"), ("tenant-globex", "Globex Operations")]
# Demo credentials for local development only. Documented in README; never for production.
DEMO_USERS = [
    ("user-acme-admin", "tenant-acme", "admin@acme.example", "admin123", "admin"),
    ("user-acme-operator", "tenant-acme", "operator@acme.example", "operator123", "operator"),
    ("user-acme-viewer", "tenant-acme", "viewer@acme.example", "viewer123", "viewer"),
    ("user-globex-admin", "tenant-globex", "admin@globex.example", "admin123", "admin"),
    ("user-globex-operator", "tenant-globex", "operator@globex.example", "operator123", "operator"),
]


def seed(db: Session) -> None:
    for tenant_id, name in DEMO_TENANTS:
        if db.get(Tenant, tenant_id) is None:
            db.add(Tenant(id=tenant_id, name=name))
    db.flush()
    for user_id, tenant_id, email, password, role in DEMO_USERS:
        if db.get(User, user_id) is None:
            db.add(
                User(
                    id=user_id,
                    tenant_id=tenant_id,
                    email=email,
                    password_hash=hash_password(password),
                    role=role,
                )
            )
    db.commit()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------- auth deps
class Principal:
    def __init__(self, user_id: str, tenant_id: str, role: str, jti: str = "", exp: int = 0):
        self.user_id, self.tenant_id, self.role = user_id, tenant_id, role
        self.jti, self.exp = jti, exp


def current_principal(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    # Identity comes ONLY from the verified session token. Nothing the
    # client sends in the body, query string, or other headers can change
    # who this request is.
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthenticated", "Missing bearer token")
    try:
        claims = verify_token(authorization.split(" ", 1)[1].strip())
    except TokenError as exc:
        raise ApiError(401, "unauthenticated", f"Invalid token: {exc}") from exc
    # Day 2: a logged-out session is dead even if signature/expiry are fine.
    if db.get(RevokedSession, claims["jti"]) is not None:
        raise ApiError(401, "unauthenticated", "Session has been revoked")
    return Principal(claims["sub"], claims["tenant_id"], claims["role"],
                     jti=claims["jti"], exp=int(claims["exp"]))


def require_roles(*roles: str):
    def dep(
        request: Request,
        principal: Principal = Depends(current_principal),
        db: Session = Depends(get_db),
    ) -> Principal:
        if principal.role not in roles:
            # Denied attempts are audited too: who tried what, and when.
            audit(db, principal, request, "auth.forbidden", "route",
                  request.url.path, f"role={principal.role}")
            db.commit()
            raise ApiError(403, "forbidden", f"Role '{principal.role}' cannot perform this action")
        return principal

    return dep


def audit(db: Session, principal: Principal, request: Request, action: str,
          resource_type: str, resource_id: str = "", detail: str = "") -> None:
    db.add(
        AuditLog(
            id=str(uuid.uuid4()),
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            request_id=getattr(request.state, "request_id", ""),
            detail=detail,
        )
    )


# ---------------------------------------------------------------- health
@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception:  # noqa: BLE001
        db_status = "unreachable"
    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "service": "api-gateway",
        "day": 2,
        "database": {"kind": settings.database_kind, "status": db_status},
        "cache": {"mode": cache.mode},
        "llm_gateway": {"status": "not_configured", "note": "No model on Day 1 by design"},
    }


@app.get("/health/ready")
def ready(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"ready": True, "database_kind": settings.database_kind, "cache_mode": cache.mode}


# ---------------------------------------------------------------- auth
@app.post("/auth/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect")
    principal = Principal(user.id, user.tenant_id, user.role)
    audit(db, principal, request, "auth.login", "user", user.id)
    db.commit()
    return {
        "access_token": issue_token(user.id, user.tenant_id, user.role),
        "token_type": "bearer",
        "expires_in": settings.token_ttl_seconds,
        "user": {"id": user.id, "email": user.email, "tenant_id": user.tenant_id, "role": user.role},
    }


@app.get("/auth/me")
def me(principal: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    user = db.get(User, principal.user_id)
    if user is None or user.tenant_id != principal.tenant_id:
        raise ApiError(401, "unauthenticated", "Session user no longer exists")
    tenant = db.get(Tenant, principal.tenant_id)
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role,
        "tenant": {"id": principal.tenant_id, "name": tenant.name if tenant else principal.tenant_id},
    }


@app.post("/auth/logout")
def logout(request: Request, principal: Principal = Depends(current_principal),
           db: Session = Depends(get_db)):
    """Revoke this session server-side. The same token is 401 afterwards,
    even though its signature is valid and it has not expired."""
    from datetime import datetime, timezone

    if db.get(RevokedSession, principal.jti) is None:
        db.add(RevokedSession(
            jti=principal.jti, user_id=principal.user_id,
            tenant_id=principal.tenant_id,
            expires_at=datetime.fromtimestamp(principal.exp, tz=timezone.utc) if principal.exp else None,
        ))
    audit(db, principal, request, "auth.logout", "user", principal.user_id)
    db.commit()
    return {"status": "logged_out", "session_revoked": True}


ROLE_PERMISSIONS = {
    "viewer": ["read"],
    "operator": ["read", "create", "update"],
    "admin": ["read", "create", "update", "delete", "audit"],
}


@app.get("/account")
def account(principal: Principal = Depends(current_principal),
            db: Session = Depends(get_db)):
    """The caller's own account. There is deliberately no customer_id
    parameter: editing an ID in the browser cannot open another account,
    because the account is derived from the verified session alone."""
    user = db.get(User, principal.user_id)
    if user is None or user.tenant_id != principal.tenant_id:
        raise ApiError(401, "unauthenticated", "Session user no longer exists")
    tenant = db.get(Tenant, principal.tenant_id)
    case_count = db.query(Case).filter(Case.tenant_id == principal.tenant_id).count()
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role,
        "permissions": ROLE_PERMISSIONS.get(user.role, []),
        "tenant": {"id": principal.tenant_id,
                   "name": tenant.name if tenant else principal.tenant_id},
        "tenant_case_count": case_count,
    }


# ---------------------------------------------------------------- cases
def _case_out(case: Case) -> dict:
    return CaseOut.model_validate(case, from_attributes=True).model_dump(mode="json")


def _get_case_scoped(db: Session, principal: Principal, case_id: str) -> Case:
    case = db.scalar(
        select(Case).where(Case.id == case_id, Case.tenant_id == principal.tenant_id)
    )
    if case is None:
        # Cross-tenant and missing are the same answer: existence must not leak.
        raise ApiError(404, "not_found", "Case not found")
    return case


@app.post("/cases", status_code=201)
def create_case(
    body: CaseCreate,
    request: Request,
    principal: Principal = Depends(require_roles("admin", "operator")),
    db: Session = Depends(get_db),
):
    case = Case(
        id=str(uuid.uuid4()),
        tenant_id=principal.tenant_id,  # from session only
        title=body.title,
        workflow=body.workflow.value,
        priority=body.priority.value,
        description=body.description,
        created_by=principal.user_id,
    )
    db.add(case)
    db.flush()
    audit(db, principal, request, "case.create", "case", case.id, body.workflow.value)
    db.commit()
    db.refresh(case)
    cache.delete_prefix(f"cases:{principal.tenant_id}:")
    return _case_out(case)


@app.get("/cases")
def list_cases(
    workflow: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
):
    cache_key = f"cases:{principal.tenant_id}:{workflow}:{status}:{limit}"
    cached = cache.get_json(cache_key)
    if cached is not None:
        return {"items": cached, "cache": cache.mode}
    stmt = select(Case).where(Case.tenant_id == principal.tenant_id)
    if workflow:
        stmt = stmt.where(Case.workflow == workflow)
    if status:
        stmt = stmt.where(Case.status == status)
    cases = db.scalars(stmt.order_by(Case.created_at.desc()).limit(limit)).all()
    items = [_case_out(c) for c in cases]
    cache.set_json(cache_key, items, ttl_seconds=30)
    return {"items": items, "cache": cache.mode}


@app.get("/cases/{case_id}")
def get_case(
    case_id: str,
    principal: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
):
    return _case_out(_get_case_scoped(db, principal, case_id))


@app.patch("/cases/{case_id}")
def update_case(
    case_id: str,
    body: CaseUpdate,
    request: Request,
    principal: Principal = Depends(require_roles("admin", "operator")),
    db: Session = Depends(get_db),
):
    case = _get_case_scoped(db, principal, case_id)
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(case, field, value.value if hasattr(value, "value") else value)
    audit(db, principal, request, "case.update", "case", case.id, ",".join(sorted(changes)))
    db.commit()
    db.refresh(case)
    cache.delete_prefix(f"cases:{principal.tenant_id}:")
    return _case_out(case)


@app.delete("/cases/{case_id}", status_code=204)
def delete_case(
    case_id: str,
    request: Request,
    principal: Principal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    case = _get_case_scoped(db, principal, case_id)
    audit(db, principal, request, "case.delete", "case", case.id)
    db.delete(case)
    db.commit()
    cache.delete_prefix(f"cases:{principal.tenant_id}:")
    return JSONResponse(status_code=204, content=None)


# ---------------------------------------------------------------- audit
@app.get("/audit")
def list_audit(
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.tenant_id == principal.tenant_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    ).all()
    return {
        "items": [
            AuditOut.model_validate(r, from_attributes=True).model_dump(mode="json") for r in rows
        ]
    }


# ---------------------------------------------------------------- llm gateway placeholder
@app.get("/llm/status")
def llm_status(principal: Principal = Depends(current_principal)):
    return {
        "status": "not_configured",
        "provider": None,
        "model": None,
        "note": "LLM gateway is a Day 1 placeholder. No model is called and no response is faked.",
    }


@app.post("/llm/chat")
def llm_chat(body: LlmChatRequest, principal: Principal = Depends(current_principal)):
    raise ApiError(
        501,
        "llm_not_configured",
        "LLM gateway not configured on Day 1; deterministic foundation comes first",
    )


# ---------------------------------------------------------------- loan document checker
def _get_application_scoped(db, principal, application_id):
    app_row = db.scalar(select(LoanApplication).where(
        LoanApplication.id == application_id,
        LoanApplication.tenant_id == principal.tenant_id))
    if app_row is None:
        raise ApiError(404, "not_found", "Loan application not found")
    return app_row


def _application_out(db, app_row):
    docs = db.scalars(select(LoanDocument).where(
        LoanDocument.application_id == app_row.id)).all()
    return {
        "id": app_row.id, "applicant_name": app_row.applicant_name,
        "declared_monthly_income": app_row.declared_monthly_income,
        "loan_amount": app_row.loan_amount, "status": app_row.status,
        "documents": [{"id": d.id, "doc_type": d.doc_type, "filename": d.filename,
                       "checksum": d.checksum[:12], "status": d.status,
                       "extractor": d.extractor,
                       "extracted": json.loads(d.extracted_json) if d.extracted_json else None}
                      for d in docs],
        "missing_documents": [t for t in REQUIRED_DOCS
                              if t not in {d.doc_type for d in docs}],
    }


@app.post("/loan/applications", status_code=201)
def create_loan_application(body: LoanApplicationCreate, request: Request,
                            principal=Depends(require_roles("admin", "operator")),
                            db: Session = Depends(get_db)):
    row = LoanApplication(id=str(uuid.uuid4()), tenant_id=principal.tenant_id,
                          applicant_name=body.applicant_name,
                          declared_monthly_income=body.declared_monthly_income,
                          loan_amount=body.loan_amount, created_by=principal.user_id)
    db.add(row); db.flush()
    audit(db, principal, request, "loan.application.create", "loan_application", row.id)
    db.commit()
    return _application_out(db, row)


@app.get("/loan/applications")
def list_loan_applications(principal=Depends(current_principal),
                           db: Session = Depends(get_db)):
    rows = db.scalars(select(LoanApplication).where(
        LoanApplication.tenant_id == principal.tenant_id)
        .order_by(LoanApplication.created_at.desc())).all()
    return {"items": [_application_out(db, r) for r in rows]}


@app.post("/loan/applications/{application_id}/documents", status_code=201)
def ingest_loan_document(application_id: str, body: LoanDocumentIngest, request: Request,
                         principal=Depends(require_roles("admin", "operator")),
                         db: Session = Depends(get_db)):
    """Ingestion only: store, checksum, dedupe. No model is called here."""
    app_row = _get_application_scoped(db, principal, application_id)
    digest = checksum(body.content_text)
    existing = db.scalar(select(LoanDocument).where(
        LoanDocument.application_id == app_row.id,
        LoanDocument.doc_type == body.doc_type,
        LoanDocument.checksum == digest))
    if existing is not None:
        return {"document_id": existing.id, "status": "duplicate_ignored",
                "checksum": digest[:12]}
    doc = LoanDocument(id=str(uuid.uuid4()), tenant_id=principal.tenant_id,
                       application_id=app_row.id, doc_type=body.doc_type,
                       filename=body.filename, checksum=digest,
                       content_text=body.content_text)
    db.add(doc); db.flush()
    audit(db, principal, request, "loan.document.ingest", "loan_document", doc.id,
          body.doc_type)
    db.commit()
    return {"document_id": doc.id, "status": "ingested", "checksum": digest[:12],
            "note": "Stored and deduped. Extraction runs separately on /check."}


@app.post("/loan/applications/{application_id}/check")
def check_loan_application(application_id: str, request: Request,
                           principal=Depends(require_roles("admin", "operator")),
                           db: Session = Depends(get_db)):
    """Extraction (model/demo) on ingested text, then deterministic cross-check."""
    app_row = _get_application_scoped(db, principal, application_id)
    docs = db.scalars(select(LoanDocument).where(
        LoanDocument.application_id == app_row.id)).all()
    extracted: dict[str, ExtractedFields] = {}
    for doc in docs:  # latest ingested document per type wins
        fields, label = extract_fields(doc.doc_type, doc.content_text)
        doc.extracted_json = fields.model_dump_json()
        doc.extractor = label
        doc.status = "extracted"
        extracted[doc.doc_type] = fields
    flags = cross_check(app_row.applicant_name, app_row.declared_monthly_income, extracted)
    app_row.status = "needs_review" if flags else "ready_for_decision"
    review = LoanReview(id=str(uuid.uuid4()), tenant_id=principal.tenant_id,
                        application_id=app_row.id, flags_json=json.dumps(flags))
    db.add(review)
    audit(db, principal, request, "loan.check", "loan_application", app_row.id,
          f"flags={len(flags)}")
    db.commit()
    return {"application": _application_out(db, app_row), "flags": flags,
            "review_id": review.id, "status": app_row.status}


@app.get("/loan/review-queue")
def loan_review_queue(principal=Depends(current_principal),
                      db: Session = Depends(get_db)):
    rows = db.scalars(select(LoanReview).where(
        LoanReview.tenant_id == principal.tenant_id, LoanReview.status == "pending")
        .order_by(LoanReview.created_at.desc())).all()
    items = []
    for r in rows:
        app_row = db.get(LoanApplication, r.application_id)
        items.append({"review_id": r.id, "application_id": r.application_id,
                      "applicant_name": app_row.applicant_name if app_row else "",
                      "flags": json.loads(r.flags_json), "status": r.status})
    return {"items": items}


@app.post("/loan/reviews/{review_id}/decision")
def decide_loan_review(review_id: str, body: LoanReviewDecision, request: Request,
                       principal=Depends(require_roles("admin", "operator")),
                       db: Session = Depends(get_db)):
    review = db.scalar(select(LoanReview).where(
        LoanReview.id == review_id, LoanReview.tenant_id == principal.tenant_id))
    if review is None:
        raise ApiError(404, "not_found", "Review not found")
    review.status = "decided"; review.decision = body.decision
    review.decided_by = principal.user_id
    app_row = db.get(LoanApplication, review.application_id)
    if app_row:
        app_row.status = {"approve": "approved",
                          "request_documents": "collecting_documents",
                          "reject": "rejected"}[body.decision]
    audit(db, principal, request, "loan.review.decision", "loan_review", review.id,
          body.decision)
    db.commit()
    return {"review_id": review.id, "decision": body.decision,
            "application_status": app_row.status if app_row else None}
