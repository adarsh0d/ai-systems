"""Day 1 vertical slice: multi-tenant foundation.

Security invariants (tested in backend/tests/test_api.py):
1. tenant_id is taken ONLY from the verified session token, never from
   request bodies, query params, or headers supplied by the client.
2. Every case/audit query is scoped by tenant_id; a cross-tenant id is
   indistinguishable from a missing one (404), so existence does not leak.
3. RBAC: viewer = read-only, operator = create/update, admin = + delete + audit.
4. No model is configured on Day 1; the LLM gateway says so (501) instead
   of faking a response.
"""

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
from .db import AuditLog, Base, Case, SessionLocal, Tenant, User, engine
from .schemas import AuditOut, CaseCreate, CaseOut, CaseUpdate, LlmChatRequest, LoginRequest
from .security import TokenError, hash_password, issue_token, verify_password, verify_token

@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="Enterprise AI Operations Platform API", version="0.1.0-day1", lifespan=lifespan)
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
    def __init__(self, user_id: str, tenant_id: str, role: str):
        self.user_id, self.tenant_id, self.role = user_id, tenant_id, role


def current_principal(authorization: str | None = Header(default=None)) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "unauthenticated", "Missing bearer token")
    try:
        claims = verify_token(authorization.split(" ", 1)[1].strip())
    except TokenError as exc:
        raise ApiError(401, "unauthenticated", f"Invalid token: {exc}") from exc
    return Principal(claims["sub"], claims["tenant_id"], claims["role"])


def require_roles(*roles: str):
    def dep(principal: Principal = Depends(current_principal)) -> Principal:
        if principal.role not in roles:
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
        "day": 1,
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
