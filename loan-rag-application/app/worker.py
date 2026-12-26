"""Durable worker: polls the database for queued/stale workflows.

This is the dependency-free execution path (SQLite or Postgres): the
database is the queue, checkpoints are the resume state, leases +
fencing tokens make concurrent workers safe. Run several replicas:

    python -m app.worker            # loop
    python -m app.worker --once     # one sweep (cron / tests)

For higher throughput, app/infrastructure/celery_app.py provides a
Celery+Redis adapter over the same WorkflowService.process(); it is
optional and not required by the API or tests.
"""
from __future__ import annotations

import argparse
import time
import uuid

from sqlalchemy import select

from app.infrastructure.database import SessionLocal, WorkflowRecord, init_db
from app.runtime.observability import log_event
from app.services.workflow_service import WorkflowService


def sweep(service: WorkflowService, worker_id: str, limit: int = 20) -> list[dict]:
    """Recover stale workflows, then process queued ones. Returns results."""
    results = []
    for item in service.recover_stale(actor_id=worker_id):
        results.append({"workflow_id": item["workflow_id"], "action": "recovered"})
    with SessionLocal() as session:
        queued = session.execute(
            select(WorkflowRecord)
            .where(WorkflowRecord.status == "queued")
            .order_by(WorkflowRecord.created_at)
            .limit(limit)
        ).scalars().all()
        targets = [(record.id, record.tenant_id) for record in queued]
    for workflow_id, tenant_id in targets:
        result = service.process(workflow_id, tenant_id, worker_id=worker_id)
        results.append({"workflow_id": workflow_id, "action": "processed",
                        "status": result.get("status")})
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Loan RAG workflow worker")
    parser.add_argument("--once", action="store_true", help="single sweep, then exit")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args()
    init_db()
    service = WorkflowService()
    worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    log_event("worker.started", worker_id=worker_id)
    while True:
        results = sweep(service, worker_id)
        if results:
            log_event("worker.sweep", worker_id=worker_id, results=len(results))
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
