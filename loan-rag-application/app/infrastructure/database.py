from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.core.config import DATABASE_URL

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class WorkflowRecord(Base):
    __tablename__ = "workflows"
    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_idempotency"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    application_id: Mapped[str] = mapped_column(String(100))
    # queued | processing | pending_human_review | needs_information |
    # approved | rejected | failed | dead_letter
    status: Mapped[str] = mapped_column(String(40), default="queued")
    request_payload: Mapped[dict] = mapped_column(JSON)
    result_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Recovery bookkeeping: how many process() runs, where it failed, and
    # how many explicit recoveries were requested.
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    recovery_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_step: Mapped[str | None] = mapped_column(String(60), nullable=True)
    last_error_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CheckpointRecord(Base):
    """One row per agent step per workflow: the resume point.

    A completed checkpoint's output is reused verbatim on recovery, so
    finished agents never re-run (and their side effects, if any are
    added later, must be keyed by `step_idempotency_key`). A checkpoint
    is only reused when `input_hash` still matches the workflow payload
    plus its dependency outputs; otherwise the step re-runs.
    """

    __tablename__ = "workflow_checkpoints"
    __table_args__ = (
        UniqueConstraint("workflow_id", "step_name", name="uq_workflow_step"),
        UniqueConstraint("tenant_id", "step_idempotency_key", name="uq_step_idempotency"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    step_name: Mapped[str] = mapped_column(String(60))
    step_index: Mapped[int] = mapped_column(Integer)
    # pending | running | completed | failed
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    input_hash: Mapped[str] = mapped_column(String(64), default="")
    step_idempotency_key: Mapped[str] = mapped_column(String(255))
    output_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Worker lease + fencing token: a crashed worker's step can be
    # reclaimed after lease expiry, and a zombie worker holding an old
    # fencing token cannot overwrite the new owner's checkpoint.
    lease_owner: Mapped[str | None] = mapped_column(String(60), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fencing_token: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RecoveryAttemptRecord(Base):
    """Idempotency record for POST /workflows/{id}/recover calls."""

    __tablename__ = "workflow_recovery_attempts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "workflow_id", "idempotency_key",
            name="uq_recovery_idempotency",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str] = mapped_column(String(100))
    from_step: Mapped[str | None] = mapped_column(String(60), nullable=True)
    forced: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditRecord(Base):
    __tablename__ = "audit_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    actor_id: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON)
    # Hash chain: record_hash covers prev_hash + canonical record content,
    # so edits/deletions in the audit trail are detectable (tamper-evident,
    # not tamper-proof: anchor the head hash externally in production).
    seq: Mapped[int] = mapped_column(Integer, default=0)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    record_hash: Mapped[str] = mapped_column(String(64), default="")
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ToolExecutionRecord(Base):
    """Every tool call through the tool gateway: safety + idempotency log.

    Raw inputs are never stored (hash only); outputs are stored only for
    tools whose spec allows it, so a crash after a tool call but before
    the step checkpoint can reuse the result instead of re-executing.
    """

    __tablename__ = "tool_executions"
    # No unique constraint on the key: denied/failed attempts are logged
    # under the same key as the eventual success. Replay checks for a
    # completed row; production should add a partial unique index on
    # (tenant_id, idempotency_key) WHERE status='completed'.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    agent: Mapped[str] = mapped_column(String(60), default="system")
    side_effect: Mapped[str] = mapped_column(String(20), default="read")
    # completed | failed | denied | timed_out | reused
    status: Mapped[str] = mapped_column(String(20))
    idempotency_key: Mapped[str] = mapped_column(String(255), index=True)
    input_hash: Mapped[str] = mapped_column(String(64))
    output_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    output_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HumanTaskRecord(Base):
    """Human escalation queue: review, missing info, failure intervention."""

    __tablename__ = "human_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    task_type: Mapped[str] = mapped_column(String(60))
    # low | normal | high | critical
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    reason_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    # open | claimed | resolved | cancelled
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    assignee_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(60), nullable=True)
    resolution_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvalRunRecord(Base):
    __tablename__ = "eval_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    dataset_version: Mapped[str] = mapped_column(String(60))
    model_fingerprint: Mapped[str] = mapped_column(String(255), default="")
    metrics: Mapped[dict] = mapped_column(JSON)
    gate_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SpanRecord(Base):
    """Persisted execution spans (step/tool/model) for trace inspection."""

    __tablename__ = "execution_spans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    span_name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="ok")
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    attributes: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OutboxRecord(Base):
    __tablename__ = "outbox"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# Columns added after the first release. create_all() does not alter
# existing tables, so add them in place for SQLite/Postgres demo
# databases. Production should use Alembic migrations instead.
_ADDED_COLUMNS = {
    "workflows": {
        "attempt_count": "INTEGER DEFAULT 0",
        "recovery_count": "INTEGER DEFAULT 0",
        "failed_step": "VARCHAR(60)",
        "last_error_type": "VARCHAR(120)",
    },
    "audit_records": {
        "seq": "INTEGER DEFAULT 0",
        "prev_hash": "VARCHAR(64) DEFAULT ''",
        "record_hash": "VARCHAR(64) DEFAULT ''",
        "trace_id": "VARCHAR(64)",
    },
}


def _ensure_added_columns() -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in present:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db():
    Base.metadata.create_all(engine)
    _ensure_added_columns()
