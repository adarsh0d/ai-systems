"""Tool safety gateway: the only path agents use to call tools.

Controls, in order, for every call:
1. Allowlist: unknown tool names are denied (the model/agent cannot
   invent tools).
2. Authorization: the calling agent role must be in the tool's
   allowed_roles.
3. Schema: inputs validated by a strict Pydantic model (extra=forbid),
   so injected/extra fields are rejected, never passed through.
4. Side-effect policy: write/financial tools require an approval_id
   (human approval) and an idempotency key; read tools may not mutate.
5. Idempotency: a completed execution with the same tenant+key returns
   the stored output instead of re-executing (crash-safe resume).
6. Timeout + output size cap + redaction; every attempt (including
   denials) is persisted to tool_executions and audited.

Timeout note: a timed-out handler thread cannot be killed in Python;
the call is marked timed_out and its result discarded. Handlers for
side-effecting tools must therefore be idempotent downstream as well.
"""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.infrastructure.database import SessionLocal, ToolExecutionRecord
from app.runtime.audit import append_audit
from app.runtime.observability import metrics, record_span
from app.runtime.security import canonical_hash, sanitize

MAX_OUTPUT_BYTES = 64_000


class ToolDenied(Exception):
    """Policy denial: unknown tool, role, approval, or schema failure."""


class ToolTimeout(Exception):
    pass


@dataclass
class ToolContext:
    tenant_id: str
    agent: str
    role: str = "agent"
    workflow_id: str | None = None
    actor_id: str = "system"
    idempotency_prefix: str = ""


@dataclass
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], dict]
    side_effect: str = "read"  # read | write | financial
    allowed_roles: tuple[str, ...] = ("agent", "reviewer", "administrator")
    timeout_seconds: float = 10.0
    store_output: bool = True
    requires_approval: bool = field(init=False)

    def __post_init__(self):
        if self.side_effect not in {"read", "write", "financial"}:
            raise ValueError(f"Unknown side_effect: {self.side_effect}")
        self.requires_approval = self.side_effect != "read"


class ToolGateway:
    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def describe(self) -> list[dict]:
        return [
            {"name": spec.name, "description": spec.description,
             "side_effect": spec.side_effect,
             "requires_approval": spec.requires_approval,
             "allowed_roles": list(spec.allowed_roles),
             "timeout_seconds": spec.timeout_seconds}
            for spec in sorted(self._tools.values(), key=lambda s: s.name)
        ]

    def _persist(self, context: ToolContext, spec: ToolSpec | None, *,
                 status: str, idempotency_key: str, input_hash: str,
                 output: dict | None = None, approval_id: str | None = None,
                 duration_ms: float | None = None, error_type: str | None = None):
        with SessionLocal.begin() as session:
            record = ToolExecutionRecord(
                id=str(uuid.uuid4()),
                workflow_id=context.workflow_id,
                tenant_id=context.tenant_id,
                tool_name=spec.name if spec else "unknown",
                agent=context.agent,
                side_effect=spec.side_effect if spec else "read",
                status=status,
                idempotency_key=idempotency_key,
                input_hash=input_hash,
                output_payload=output if (spec and spec.store_output) else None,
                output_hash=canonical_hash(output) if output is not None else None,
                approval_id=approval_id,
                duration_ms=duration_ms,
                error_type=error_type,
            )
            session.add(record)
            if context.workflow_id:
                append_audit(
                    session, context.workflow_id, context.tenant_id,
                    context.actor_id, f"tool.{status}",
                    {"tool": record.tool_name, "agent": context.agent,
                     "side_effect": record.side_effect,
                     "error_type": error_type},
                )
                record_span(session, workflow_id=context.workflow_id,
                            tenant_id=context.tenant_id,
                            span_name=f"tool:{record.tool_name}",
                            status="ok" if status in {"completed", "reused"} else "error",
                            duration_ms=duration_ms,
                            attributes={"agent": context.agent, "status": status})
        metrics.inc("tool_executions_total",
                    {"tool": spec.name if spec else "unknown", "status": status})
        return record

    def execute(self, name: str, payload: dict, context: ToolContext, *,
                idempotency_key: str, approval_id: str | None = None) -> dict:
        input_hash = canonical_hash(payload or {})
        spec = self._tools.get(name)
        if spec is None:
            self._persist(context, None, status="denied",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          error_type="UnknownTool")
            raise ToolDenied(f"Tool not allowlisted: {name}")
        if context.role not in spec.allowed_roles:
            self._persist(context, spec, status="denied",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          error_type="RoleDenied")
            raise ToolDenied(f"Role {context.role} may not call tool {name}.")
        try:
            validated = spec.input_model.model_validate(payload)
        except ValidationError as exc:
            self._persist(context, spec, status="denied",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          error_type="SchemaValidation")
            raise ToolDenied(f"Invalid input for tool {name}: {exc.error_count()} error(s).")
        if spec.requires_approval and not approval_id:
            self._persist(context, spec, status="denied",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          error_type="ApprovalRequired")
            raise ToolDenied(
                f"Tool {name} has side effects ({spec.side_effect}) and "
                "requires human approval before execution."
            )
        if spec.side_effect != "read" and not idempotency_key:
            raise ToolDenied(f"Tool {name} requires an idempotency key.")

        # Idempotent replay: same tenant+key+input already completed.
        with SessionLocal() as session:
            existing = session.execute(
                select(ToolExecutionRecord).where(
                    ToolExecutionRecord.tenant_id == context.tenant_id,
                    ToolExecutionRecord.idempotency_key == idempotency_key,
                    ToolExecutionRecord.status == "completed",
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.input_hash != input_hash or existing.tool_name != name:
                    raise ToolDenied(
                        "Idempotency key reused with a different tool/input."
                    )
                metrics.inc("tool_executions_total",
                            {"tool": name, "status": "reused"})
                if existing.output_payload is not None:
                    return existing.output_payload
                # Output not stored (side-effecting tool): still never
                # re-execute; report the replay instead.
                return {"replayed": True, "tool": name,
                        "idempotency_key": idempotency_key}

        started = time.monotonic()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(spec.handler, validated, context)
                output = future.result(timeout=spec.timeout_seconds)
        except FutureTimeout:
            duration_ms = (time.monotonic() - started) * 1000
            self._persist(context, spec, status="timed_out",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          approval_id=approval_id, duration_ms=duration_ms,
                          error_type="ToolTimeout")
            raise ToolTimeout(f"Tool {name} timed out after {spec.timeout_seconds}s.")
        except ToolDenied:
            raise
        except Exception as exc:
            duration_ms = (time.monotonic() - started) * 1000
            self._persist(context, spec, status="failed",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          approval_id=approval_id, duration_ms=duration_ms,
                          error_type=type(exc).__name__)
            raise
        duration_ms = (time.monotonic() - started) * 1000
        if not isinstance(output, dict):
            output = {"result": output}
        if len(json.dumps(output, default=str).encode()) > MAX_OUTPUT_BYTES:
            self._persist(context, spec, status="failed",
                          idempotency_key=idempotency_key, input_hash=input_hash,
                          approval_id=approval_id, duration_ms=duration_ms,
                          error_type="OutputTooLarge")
            raise ToolDenied(f"Tool {name} output exceeds size cap.")
        self._persist(context, spec, status="completed",
                      idempotency_key=idempotency_key, input_hash=input_hash,
                      output=sanitize(output, max_str=4000),
                      approval_id=approval_id, duration_ms=duration_ms)
        metrics.observe_seconds("tool_duration_seconds", duration_ms / 1000,
                                {"tool": name})
        return output
