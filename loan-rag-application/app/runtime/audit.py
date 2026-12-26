"""Tamper-evident, hash-chained audit trail.

Each record's hash covers the previous record's hash plus the canonical
record content (per workflow). Editing, deleting, or reordering a record
breaks verification. This is tamper-evident, not tamper-proof: an
attacker with full DB write access could recompute the chain, so
production should anchor the head hash externally (WORM storage /
transparency log) and restrict DB writes to the application role.
Details are PII-redacted before storage.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.infrastructure.database import AuditRecord
from app.runtime.observability import current_trace_id, log_event, metrics
from app.runtime.security import canonical_hash, sanitize


def _record_content(record: AuditRecord) -> dict:
    return {
        "workflow_id": record.workflow_id,
        "tenant_id": record.tenant_id,
        "actor_id": record.actor_id,
        "action": record.action,
        "details": record.details,
        "seq": record.seq,
        "prev_hash": record.prev_hash,
        "trace_id": record.trace_id,
    }


def append_audit(session, workflow_id, tenant_id, actor_id, action, details) -> AuditRecord:
    last = session.execute(
        select(AuditRecord)
        .where(AuditRecord.workflow_id == workflow_id)
        .order_by(AuditRecord.seq.desc(), AuditRecord.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    record = AuditRecord(
        id=str(uuid.uuid4()),
        workflow_id=workflow_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        action=action,
        details=sanitize(details or {}),
        seq=(last.seq + 1) if last else 1,
        prev_hash=(last.record_hash if last else ""),
        trace_id=current_trace_id(),
    )
    record.record_hash = canonical_hash(_record_content(record))
    session.add(record)
    session.flush()
    metrics.inc("audit_events_total", {"action": action})
    log_event("audit", workflow_id=workflow_id, tenant_id=tenant_id,
              actor_id=actor_id, action=action)
    return record


def verify_chain(session, workflow_id: str, tenant_id: str) -> dict:
    records = session.execute(
        select(AuditRecord)
        .where(AuditRecord.workflow_id == workflow_id,
               AuditRecord.tenant_id == tenant_id)
        .order_by(AuditRecord.seq, AuditRecord.created_at)
    ).scalars().all()
    prev_hash = ""
    for index, record in enumerate(records):
        if not record.record_hash:
            return {"valid": False, "records": len(records),
                    "broken_at_seq": record.seq,
                    "reason": "legacy record without hash"}
        if record.prev_hash != prev_hash:
            return {"valid": False, "records": len(records),
                    "broken_at_seq": record.seq,
                    "reason": "prev_hash does not match previous record"}
        if canonical_hash(_record_content(record)) != record.record_hash:
            return {"valid": False, "records": len(records),
                    "broken_at_seq": record.seq,
                    "reason": "record content does not match its hash"}
        prev_hash = record.record_hash
    return {"valid": True, "records": len(records),
            "head_hash": prev_hash, "broken_at_seq": None, "reason": None}
