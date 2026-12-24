"""Durable workflow execution: queue, retries, dead-letter, resume --
and the external replacement/refund API client.

Flow: human approval -> workflow state `approved` -> a job is enqueued
(idempotency key = approval id) -> a worker claims due jobs and calls
the external replacement API through `ReplacementAPIClient` (timeout,
exponential backoff, same idempotency key on every attempt) -> success
marks job + workflow `completed` and only then is the request saved;
repeated failure dead-letters the job for inspection, and
`resume_job` requeues it. Resuming (or re-approving, or a worker
crashing after the external call succeeded) never repeats the side
effect: the job enqueue is idempotent, a succeeded job is returned
as-is, and the external API dedupes on the idempotency key.

The external API here is a labelled demo fake (`FakeReplacementAPI`)
with injectable failures; production points the same client at the
real orders/fulfilment service.

Workers are fenced: claiming a job takes a monotonic fencing token
(app/db.py), the token is checked immediately before the external
side effect and guards the completion/failure commit. A slow worker
whose lease expired and was taken over by a resumed worker therefore
cannot commit over -- or fail -- the resumed worker's job, and its
stale outcome is reported as `fenced`, never applied. Before the
side effect the caller may also verify the job payload (the human
approval payload hash) via `before_execute`; a mismatch refuses
execution without calling the external API.
"""
import threading
import time
import uuid

from .db import FencingTokenError


class ExternalAPIError(Exception):
    """Retryable external failure (5xx / timeout / connection)."""


class FakeReplacementAPI:
    """Demo fake of the external replacement/refund service.

    Records every call; the *side effect* (creating the replacement)
    happens once per idempotency key no matter how many times the
    call is retried -- that dedupe is the contract the real service
    must honour. `fail_next` / `always_fail` inject failures for
    retry/dead-letter tests; `latency_s` simulates a slow service.
    """
    is_demo_fake = True

    def __init__(self):
        self.calls: list[dict] = []
        self.created: dict[str, dict] = {}   # idempotency_key -> record
        self.fail_next = 0
        self.always_fail = False
        self.latency_s = 0.0
        self._lock = threading.Lock()

    def create_request(self, *, idempotency_key: str, case_id: str,
                       customer_id: str, order_id: str,
                       action: str, sku: str = "", reason: str = "",
                       request_id: str = "",
                       payload_hash: str = "") -> dict:
        with self._lock:
            self.calls.append({"idempotency_key": idempotency_key,
                               "case_id": case_id, "order_id": order_id,
                               "action": action, "sku": sku,
                               "reason": reason,
                               "request_id": request_id,
                               "payload_hash": payload_hash})
            if self.latency_s:
                time.sleep(self.latency_s)
            if self.always_fail or self.fail_next > 0:
                if self.fail_next > 0:
                    self.fail_next -= 1
                raise ExternalAPIError(
                    "replacement service unavailable (demo fake)")
            existing = self.created.get(idempotency_key)
            if existing is not None:
                return {**existing, "deduplicated": True}
            record = {
                "external_request_id": f"ext-{uuid.uuid4().hex[:12]}",
                "idempotency_key": idempotency_key, "case_id": case_id,
                "customer_id": customer_id, "order_id": order_id,
                "action": action, "sku": sku, "reason": reason,
                "request_id": request_id, "payload_hash": payload_hash,
                "status": "accepted",
                "deduplicated": False,
            }
            self.created[idempotency_key] = record
            return dict(record)

    def reset(self) -> None:
        with self._lock:
            self.calls.clear()
            self.created.clear()
            self.fail_next = 0
            self.always_fail = False
            self.latency_s = 0.0


class ReplacementAPIClient:
    """Client for the external replacement API: per-attempt timeout,
    exponential backoff between attempts, and the *same* idempotency
    key on every attempt so a retry after a timeout cannot create a
    second replacement. Transport is injectable (demo fake locally,
    HTTPS to the real service in production)."""

    def __init__(self, transport, *, timeout_s: float = 5.0,
                 max_attempts: int = 3, backoff_base_s: float = 0.05,
                 sleep=time.sleep):
        self.transport = transport
        self.timeout_s = timeout_s
        self.max_attempts = max_attempts
        self.backoff_base_s = backoff_base_s
        self._sleep = sleep
        self.last_attempts = 0
        self.last_backoffs: list[float] = []

    def create_request(self, *, idempotency_key: str, case_id: str,
                       customer_id: str, order_id: str,
                       action: str, sku: str = "", reason: str = "",
                       request_id: str = "",
                       payload_hash: str = "") -> dict:
        self.last_attempts = 0
        self.last_backoffs = []
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            self.last_attempts = attempt
            started = time.monotonic()
            try:
                result = self.transport.create_request(
                    idempotency_key=idempotency_key, case_id=case_id,
                    customer_id=customer_id, order_id=order_id,
                    action=action, sku=sku, reason=reason,
                    request_id=request_id, payload_hash=payload_hash)
                if time.monotonic() - started > self.timeout_s:
                    # The call may have landed; retrying is safe only
                    # because the idempotency key is unchanged.
                    raise ExternalAPIError(
                        f"replacement API timed out after "
                        f"{self.timeout_s}s")
                return result
            except ExternalAPIError as exc:
                last_error = exc
                if attempt < self.max_attempts:
                    backoff = self.backoff_base_s * (2 ** (attempt - 1))
                    self.last_backoffs.append(backoff)
                    self._sleep(backoff)
        raise ExternalAPIError(
            f"replacement API failed after {self.max_attempts} "
            f"attempts: {last_error}")


def process_jobs(db, client: ReplacementAPIClient, *, on_success=None,
                 before_execute=None,
                 limit: int = 10, now: float | None = None,
                 worker_id: str | None = None) -> list[dict]:
    """Worker tick: claim due jobs (fenced lease) and execute them.

    Each job's external call carries the job's idempotency key and
    the approved payload fields. `before_execute(job)`, when given,
    runs after the fencing check and before the side effect -- the
    caller verifies the human-approval payload hash there; raising
    refuses execution (job failed/dead-lettered, external API never
    called). Success -> job succeeded + workflow completed +
    on_success(job, result) (the caller saves the request there),
    committed under the fencing token. Failure -> job requeued with
    exponential backoff, or dead-lettered when its attempts are
    spent; workflow mirrors executing/failed/dead_letter. A stale
    worker (fencing token no longer current) gets a `fenced`
    outcome and changes nothing. Returns one outcome per job.
    """
    outcomes = []
    for job in db.claim_due_jobs(limit=limit, now=now,
                                 worker_id=worker_id):
        payload = job["payload"]
        workflow_id = job["workflow_id"]
        token = job["fencing_token"]
        if workflow_id:
            try:
                db.transition_workflow(workflow_id, "executing")
            except Exception:
                pass  # state mirror must not block execution
        try:
            # Fencing guard immediately before the side effect, then
            # caller verification (approval payload hash).
            db.assert_fencing_token(job["job_id"], token)
            if before_execute is not None:
                before_execute(job)
            result = client.create_request(
                idempotency_key=job["idempotency_key"],
                case_id=payload["case_id"],
                customer_id=payload["customer_id"],
                order_id=payload["order_id"], action=payload["action"],
                sku=payload.get("sku", ""), reason=payload.get("reason", ""),
                request_id=payload.get("request_id", ""),
                payload_hash=payload.get("payload_hash", ""))
        except FencingTokenError as exc:
            outcomes.append({"job_id": job["job_id"], "status": "fenced",
                             "attempts": job["attempts"],
                             "fencing_token": token, "error": str(exc)})
            continue
        except Exception as exc:
            # Job-level backoff grows with attempts already spent.
            backoff = client.backoff_base_s * (2 ** job["attempts"])
            try:
                failed = db.fail_job(job["job_id"],
                                     f"{type(exc).__name__}: {exc}",
                                     backoff, fencing_token=token)
            except FencingTokenError as fence_exc:
                outcomes.append({"job_id": job["job_id"],
                                 "status": "fenced",
                                 "attempts": job["attempts"],
                                 "fencing_token": token,
                                 "error": str(fence_exc)})
                continue
            if workflow_id:
                try:
                    db.transition_workflow(
                        workflow_id,
                        "dead_letter" if failed["status"] == "dead_letter"
                        else "failed",
                        payload={"last_error": failed["last_error"]})
                except Exception:
                    pass
            outcomes.append({"job_id": job["job_id"],
                             "status": failed["status"],
                             "attempts": failed["attempts"],
                             "fencing_token": token,
                             "error": failed["last_error"]})
            continue
        try:
            completed = db.complete_job(job["job_id"], result,
                                        fencing_token=token)
        except FencingTokenError as exc:
            # Resumed worker already owns/finished this job: the
            # stale completion is refused, on_success never runs,
            # and the external dedupe key prevented a second effect.
            outcomes.append({"job_id": job["job_id"], "status": "fenced",
                             "attempts": job["attempts"],
                             "fencing_token": token, "error": str(exc)})
            continue
        if workflow_id:
            try:
                db.transition_workflow(
                    workflow_id, "completed",
                    payload={"external_request_id":
                             result.get("external_request_id")})
            except Exception:
                pass
        if on_success is not None:
            on_success(completed, result)
        outcomes.append({"job_id": job["job_id"], "status": "succeeded",
                         "attempts": completed["attempts"],
                         "fencing_token": token,
                         "result": result})
    return outcomes


def resume_job(db, client: ReplacementAPIClient, job_id: str, *,
               on_success=None, before_execute=None) -> dict:
    """Resume a dead-lettered/failed job and run the worker.

    A job that already succeeded is returned unchanged -- resume
    never repeats a finished side effect. Requeueing fences out any
    worker still holding the old lease (fresh fencing token)."""
    job = db.requeue_job(job_id)  # raises KeyError if unknown
    if job["status"] == "succeeded":
        return {"job": job, "resumed": False, "outcomes": []}
    outcomes = process_jobs(db, client, on_success=on_success,
                            before_execute=before_execute)
    return {"job": db.get_job(job_id), "resumed": True,
            "outcomes": outcomes}
