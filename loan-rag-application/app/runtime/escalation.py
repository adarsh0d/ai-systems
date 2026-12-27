"""Human escalation: policy that decides when a person must intervene,
and the persistent task queue they work from.

Escalation is not an error path bolted on at the end: every completed
analysis is evaluated, and uncertainty (missing evidence, low policy
confidence, injection attempts, model fallback, high DTI) raises the
priority and records explicit reason codes for the reviewer.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.infrastructure.database import HumanTaskRecord
from app.runtime.audit import append_audit
from app.runtime.observability import metrics
from app.runtime.security import canonical_hash

SLA_HOURS = {"critical": 1, "high": 4, "normal": 24, "low": 72}
_PRIORITY_RANK = {"low": 0, "normal": 1, "high": 2, "critical": 3}


def evaluate_escalation(findings: list[dict], workflow_status: str) -> dict | None:
    """Return {task_type, priority, reason_codes} or None if no human needed."""
    reasons: list[str] = []
    priority = "normal"
    by_agent = {finding.get("agent"): finding for finding in findings}

    if workflow_status == "dead_letter":
        return {"task_type": "failure_intervention", "priority": "critical",
                "reason_codes": ["workflow_dead_letter"]}
    if workflow_status == "failed":
        return {"task_type": "failure_intervention", "priority": "high",
                "reason_codes": ["workflow_failed"]}

    document = by_agent.get("document", {})
    if document.get("data", {}).get("missing"):
        reasons.append("missing_evidence")
    policy = by_agent.get("policy", {})
    if policy.get("status") == "insufficient_evidence":
        reasons.append("insufficient_policy_evidence")
        priority = "high"
    generation = policy.get("data", {}).get("generation", {})
    if generation.get("provider") == "extractive_fallback":
        reasons.append("model_providers_unavailable")
    elif generation.get("fallback_used"):
        reasons.append("secondary_model_used")
    risk = by_agent.get("risk", {})
    dti = risk.get("data", {}).get("dti")
    if isinstance(dti, (int, float)) and dti > 0.40:
        reasons.append("dti_above_demo_threshold")
        priority = "high"
    brief = by_agent.get("brief", {})
    for item in brief.get("data", {}).get("checklist", []):
        if item.get("status") == "flag":
            reasons.append(f"checklist_flag:{item.get('rule')}")
            priority = "high"
        elif item.get("status") == "missing":
            reasons.append(f"checklist_missing:{item.get('rule')}")
    compliance = by_agent.get("compliance", {})
    if compliance.get("status") == "needs_information":
        reasons.append("compliance_needs_information")

    if workflow_status == "needs_information":
        return {"task_type": "request_information", "priority": priority,
                "reason_codes": reasons or ["needs_information"]}
    if workflow_status == "pending_human_review":
        # A human always decides; reasons explain what to look at first.
        return {"task_type": "human_review", "priority": priority,
                "reason_codes": reasons or ["standard_review"]}
    return None


def create_task(session, *, workflow_id, tenant_id, task_type, priority,
                reason_codes, actor_id="system") -> HumanTaskRecord:
    """Create or reuse the open task for this workflow+type+reasons."""
    fingerprint = canonical_hash(
        {"workflow_id": workflow_id, "task_type": task_type,
         "reason_codes": sorted(reason_codes)}
    )
    existing = session.execute(
        select(HumanTaskRecord).where(
            HumanTaskRecord.workflow_id == workflow_id,
            HumanTaskRecord.tenant_id == tenant_id,
            HumanTaskRecord.reason_fingerprint == fingerprint,
            HumanTaskRecord.status.in_(["open", "claimed"]),
        )
    ).scalar_one_or_none()
    if existing is not None:
        if _PRIORITY_RANK[priority] > _PRIORITY_RANK[existing.priority]:
            existing.priority = priority
            existing.updated_at = datetime.now(UTC)
        return existing
    now = datetime.now(UTC)
    task = HumanTaskRecord(
        id=str(uuid.uuid4()),
        workflow_id=workflow_id,
        tenant_id=tenant_id,
        task_type=task_type,
        priority=priority,
        reason_codes=sorted(reason_codes),
        reason_fingerprint=fingerprint,
        status="open",
        sla_due_at=now + timedelta(hours=SLA_HOURS[priority]),
    )
    session.add(task)
    session.flush()
    append_audit(session, workflow_id, tenant_id, actor_id,
                 "human_task.created",
                 {"task_id": task.id, "task_type": task_type,
                  "priority": priority, "reason_codes": task.reason_codes})
    metrics.inc("human_tasks_created_total",
                {"task_type": task_type, "priority": priority})
    return task


def task_to_dict(task: HumanTaskRecord) -> dict:
    now = datetime.now(UTC)
    sla_due = task.sla_due_at
    if sla_due is not None and sla_due.tzinfo is None:
        sla_due = sla_due.replace(tzinfo=UTC)
    return {
        "task_id": task.id,
        "workflow_id": task.workflow_id,
        "task_type": task.task_type,
        "priority": task.priority,
        "reason_codes": task.reason_codes,
        "status": task.status,
        "assignee_id": task.assignee_id,
        "resolution": task.resolution,
        "sla_due_at": sla_due.isoformat() if sla_due else None,
        "sla_breached": bool(
            sla_due and task.status in {"open", "claimed"} and now > sla_due
        ),
        "created_at": task.created_at.isoformat() if task.created_at else None,
    }
