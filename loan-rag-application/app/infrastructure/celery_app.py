"""Optional Celery + Redis adapter over the same checkpointed runtime.

Not installed by default and not exercised by the test suite: install
the `worker` extra and set REDIS_URL to use it. The database remains
the source of truth for checkpoints/idempotency, so Celery only
delivers "process this workflow" signals; duplicate deliveries are
safe because process() claims state transactionally and completed
checkpoints are reused.

    pip install -e ".[worker]"
    REDIS_URL=redis://localhost:6379/0 celery -A app.infrastructure.celery_app worker
"""
from __future__ import annotations

import os

try:
    from celery import Celery
except ImportError:  # optional dependency
    Celery = None

if Celery is not None:
    celery_app = Celery(
        "loan_rag",
        broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        backend=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    )
    celery_app.conf.update(
        task_acks_late=True,               # redeliver if worker dies
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,      # fair dispatch for long steps
        task_default_retry_delay=10,
    )

    @celery_app.task(bind=True, max_retries=3)
    def process_workflow(self, workflow_id: str, tenant_id: str):
        from app.infrastructure.database import init_db
        from app.services.workflow_service import WorkflowService

        init_db()
        result = WorkflowService().process(workflow_id, tenant_id)
        if result.get("status") == "failed":
            # Checkpointed state makes this retry resume, not restart.
            raise self.retry(countdown=min(60, 5 * (2 ** self.request.retries)))
        return result
else:
    celery_app = None
