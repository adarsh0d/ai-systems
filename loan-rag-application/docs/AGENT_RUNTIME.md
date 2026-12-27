# Production-Grade Agent Runtime

Checkpointed, resumable agent execution with a model gateway
(primary -> OpenRouter secondary -> offline extractive), tool safety,
hash-chained audit, observability, security controls, human
escalation, and an eval gate. Offline by default: no credential is
required, stored, or committed anywhere in this repository.

## Architecture

```mermaid
flowchart TB
    Client -->|HTTPS + auth + Idempotency-Key| API[FastAPI API<br/>RBAC, rate limit, trace IDs]
    API -->|submit / recover| DB[(Database<br/>workflows, checkpoints, audit,<br/>tool executions, human tasks, spans)]
    API -->|background task| Runtime
    Worker[DB-polling worker<br/>app.worker] --> Runtime
    Celery[Optional Celery + Redis<br/>adapter, not run by tests] -.-> Runtime
    subgraph Runtime[Checkpointed agent runtime]
        Doc[document] --> Policy[policy] --> Risk[risk] --> Comp[compliance] --> Brief[brief: Copilot] --> Dec[decision]
    end
    Runtime --> Tools[Tool safety gateway<br/>allowlist, schema, approval,<br/>idempotency, timeout]
    Tools --> RAG[Hybrid policy RAG<br/>tenant/role filter, citations,<br/>injection exclusion]
    RAG --> Gateway[Model gateway<br/>retry + circuit breaker]
    Gateway --> Primary[Primary model<br/>OpenAI-compatible, optional]
    Gateway -->|secondary fallback| OR[OpenRouter<br/>optional, env-only key]
    Gateway -->|last resort| Extractive[Offline extractive<br/>cited answer]
    Runtime --> Escalation[Human escalation queue<br/>priority, reason codes, SLA]
    Runtime --> Audit[Hash-chained audit<br/>+ spans + metrics]
```

## Execution states

```mermaid
stateDiagram-v2
    [*] --> queued: submit (idempotent)
    queued --> processing: worker claims
    processing --> pending_human_review: analysis complete
    processing --> needs_information: evidence missing
    processing --> failed: step failed (checkpointed)
    processing --> dead_letter: attempt budget exhausted
    processing --> queued: stale worker reclaimed
    failed --> queued: POST /recover
    dead_letter --> queued: POST /recover force=true
    needs_information --> queued: recover / resubmit
    pending_human_review --> approved: human decision
    pending_human_review --> rejected: human decision
    pending_human_review --> needs_information: human decision
    approved --> [*]
    rejected --> [*]
```

Each step (`document -> policy -> risk -> compliance -> brief -> decision`) has
a persistent checkpoint: status, attempt count, input hash, output,
lease owner/expiry, and a fencing token.

## Failure recovery and resume

```mermaid
sequenceDiagram
    participant C as Client/Operator
    participant API
    participant DB as Checkpoints + Audit
    participant W as Worker/Runtime
    C->>API: POST /workflows (Idempotency-Key)
    API->>DB: workflow queued + 5 pending checkpoints + audit
    API->>W: process(workflow)
    W->>DB: document completed (checkpoint + output)
    W->>W: policy step fails (permanent)
    W->>DB: policy checkpoint failed, workflow failed,<br/>human task created, audit workflow.failed
    C->>API: GET /workflows/{id}/checkpoints
    C->>API: POST /workflows/{id}/recover (Idempotency-Key)
    API->>DB: requeue from first incomplete step (policy)
    API->>W: process(workflow)
    W->>DB: document checkpoint reused (agent NOT re-run)
    W->>W: policy -> risk -> compliance -> decision
    W->>DB: pending_human_review + human task + audit
```

Recovery options:

```bash
# Inspect where it stopped
curl http://localhost:8000/workflows/$ID/checkpoints -H "X-Role: reviewer"
curl http://localhost:8000/workflows/$ID/audit -H "X-Role: reviewer"
curl http://localhost:8000/workflows/$ID/audit/verify -H "X-Role: reviewer"
curl http://localhost:8000/workflows/$ID/trace -H "X-Role: reviewer"

# Resume from the first incomplete checkpoint (idempotent)
curl -X POST http://localhost:8000/workflows/$ID/recover \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -H "Idempotency-Key: recover-2026-001" \
  -d '{"reason":"policy service fixed"}'

# Re-run from a specific step (invalidates it and everything downstream)
curl -X POST http://localhost:8000/workflows/$ID/recover \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -d '{"reason":"policy document corrected","from_step":"policy"}'

# Dead-lettered or stuck-processing workflows need force
curl -X POST http://localhost:8000/workflows/$ID/resume \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -d '{"reason":"root cause fixed","force":true}'

# Reclaim all stale processing workflows (admin)
curl -X POST http://localhost:8000/admin/workflows/recover-stale \
  -H "X-Role: administrator"
```

Semantics:

- **Transient failures** (timeout, connection, HTTP 429/5xx) retry the
  step in-process: exponential backoff with jitter, `Retry-After`
  honoured, `AGENT_MAX_ATTEMPTS` total tries. Each retry is audited
  (`step.retry_scheduled`).
- **Permanent failures** fail fast to `failed` with `failed_step` and
  `last_error_type` on the workflow, a failed checkpoint, and a human
  task. Completed checkpoints keep their outputs.
- **Dead letter**: after `WORKFLOW_MAX_ATTEMPTS` process runs the
  workflow is `dead_letter` (critical human task). Recovery requires
  `force=true`, which resets the attempt budget.
- **Checkpoint reuse** requires the input hash (request hash +
  dependency output hashes) to match; changed inputs invalidate the
  step and everything downstream automatically.
- **Leases + fencing**: a running step holds a lease
  (`STEP_LEASE_SECONDS`). A crashed worker's step is reclaimable after
  expiry / `STALE_PROCESSING_SECONDS`; the fencing token prevents a
  zombie worker from overwriting the new owner's checkpoint.
- **Idempotency** at three levels: workflow submission, recovery
  requests, and tool executions (plus per-step idempotency keys).
  Replaying a key with a different payload/body is a 409.
- Local drill: `ALLOW_FAILURE_INJECTION=true FAIL_ONCE_STEPS=policy`
  makes the policy step fail transiently once per workflow. Never
  enable outside local testing.

## Model gateway: primary, OpenRouter secondary, extractive

```mermaid
flowchart LR
    Q[RAG query with cited evidence] --> P{Primary configured?}
    P -->|yes| PT[Primary provider<br/>retry 429/5xx + breaker]
    P -->|no| OR
    PT -->|success + cites chunks| A[Model answer with citations]
    PT -->|transient failure / breaker open| OR[OpenRouter secondary<br/>retry + breaker]
    PT -->|400 invalid request| X[No failover:<br/>request invalid everywhere]
    OR -->|success + cites chunks| A
    OR -->|failure / uncited answer| E[Extractive cited answer<br/>not cached as model output]
```

Enable OpenRouter as the secondary fallback (environment only):

```bash
export PRIMARY_MODEL_BASE_URL="https://your-provider.example/v1"  # optional
export PRIMARY_MODEL_NAME="your-primary-model"                    # optional
export PRIMARY_MODEL_API_KEY="..."   # from your secret manager, never committed
export OPENROUTER_MODEL="provider/model-name"   # slug you have access to
export OPENROUTER_API_KEY="..."      # from your secret manager, never committed
uvicorn app.api.main:app --reload
curl http://localhost:8000/admin/model-gateway -H "X-Role: administrator"
```

Rules:

- Credentials are read from the environment at call time; they are
  never stored, logged, returned by the API, or included in results,
  audit, spans, or metrics. `python scripts/scan_secrets.py` fails CI
  if a credential-looking literal appears in the repo.
- If only OpenRouter is configured, it serves generation; if neither
  is configured, answers are offline extractive (the original mode).
- Per-provider circuit breakers (`BREAKER_FAILURE_THRESHOLD`,
  `BREAKER_RESET_SECONDS`): closed -> open (fail fast to fallback) ->
  half-open single probe -> closed. Breaker state is visible at
  `/admin/model-gateway` and `/health/ready` (configured booleans only).
- A model answer is accepted only if it cites retrieved chunk IDs
  (`[document#0]`). Uncited or empty output is rejected and the
  extractive answer is served instead. Retrieved text is passed as
  untrusted evidence data, never as instructions.
- Generation metadata (`provider`, `model`, `fallback_used`, attempts)
  is returned in RAG responses and recorded in the policy finding, so
  reviewers can see when the secondary model was used. That also
  raises a `secondary_model_used` escalation reason.
- Failed-generation extractive answers are not cached, so recovery of
  the providers is picked up immediately. Cache keys include the
  non-secret model-config fingerprint.

## Tool safety

Agents call tools only through `app/runtime/tools.py`:

| Control | Behaviour |
|---|---|
| Allowlist | Unknown tool names denied and logged |
| Authorization | Agent role must be in the tool's `allowed_roles` |
| Schema | Strict Pydantic input (`extra="forbid"`); tenant spoofing via payload rejected - tenant comes from authenticated context |
| Side effects | `write`/`financial` tools require human `approval_id` + idempotency key |
| Idempotency | Completed tenant+key returns stored output / replay marker, never re-executes |
| Timeout | Per-tool timeout; result discarded, execution marked `timed_out` |
| Output | Size cap, PII/secret redaction before persistence |
| Audit | Every attempt (completed/denied/failed/timed_out) persisted to `tool_executions` + audit + span |

Registered tools: `document_indicator_check`, `dti_calculator`,
`policy_search` (read), `notify_reviewer` (write, approval-gated,
transactional outbox). `GET /admin/tools` lists the registry.

## Audit, observability

- **Hash-chained audit**: each record hashes the previous record's
  hash + canonical content (per workflow), with sequence numbers and
  trace IDs. `GET /workflows/{id}/audit/verify` detects edits,
  deletions, and reordering. Tamper-evident, not tamper-proof: anchor
  the head hash externally (WORM/transparency log) in production.
- **Trace IDs**: `X-Trace-ID` in/out, joined across logs, audit, spans.
- **Structured JSON logs** with PII/secret redaction (emails, phones,
  SSN/card patterns, bearer tokens, sensitive keys).
- **Persisted spans** for steps/tools: `GET /workflows/{id}/trace`.
- **Metrics**: Prometheus text at `GET /metrics` (administrator only,
  no tenant labels): HTTP, workflow steps/retries/failures/recoveries,
  tool executions, human tasks, eval runs, audit events.
- **Health**: `/health/live`, `/health/ready` (DB + model configured
  booleans; readiness does not fail when models are down because the
  extractive fallback serves).

## Security

- `AUTH_MODE=demo`: header identity, **local development only**.
- `AUTH_MODE=jwt`: HS256 JWT verified with `AUTH_JWT_SECRET` from the
  environment (claims: `sub`, `tenant_id`, `role`, `exp`, optional
  `iss`/`aud`). Internet-facing production should verify OIDC/JWKS at
  the gateway and pass verified claims inward.
- Server-side RBAC permission matrix (`app/runtime/security.py`);
  tenant isolation on workflows, checkpoints, audit, traces, tasks,
  RAG corpus, and cache keys.
- Rate limiting per tenant+route (in-process token bucket; per-replica
  limit - Redis is the global-limit upgrade), request body cap,
  security headers, no-store cache control.
- Prompt-injection chunks are excluded from RAG answers and counted;
  model output must cite evidence; deterministic code (DTI, decision
  routing) never delegates arithmetic or approval to the model. A
  human always decides; the system never approves a loan.

## Human escalation

Every completed/failed analysis is evaluated
(`app/runtime/escalation.py`) and creates a deduplicated task with
priority, reason codes, and an SLA deadline:

| Reason code | Priority |
|---|---|
| `workflow_dead_letter` | critical (1h SLA) |
| `workflow_failed`, `insufficient_policy_evidence`, `dti_above_demo_threshold` | high (4h) |
| `missing_evidence`, `compliance_needs_information`, `model_providers_unavailable`, `secondary_model_used`, `standard_review` | normal (24h) |

```bash
curl "http://localhost:8000/human-tasks?status=open" -H "X-Role: reviewer"
curl -X POST http://localhost:8000/human-tasks/$TASK/claim -H "X-Role: reviewer"
curl -X POST http://localhost:8000/human-tasks/$TASK/resolve \
  -H "Content-Type: application/json" -H "X-Role: reviewer" \
  -d '{"decision":"approve","reason":"verified manually"}'
# decision: approve | reject | request_information | retry (force-recover)
```

## Evals and release gate

`GET /rag/evals`, `POST /admin/evals/run`, or
`python scripts/run_evals.py` (non-zero exit on gate failure). Cases
run in an isolated eval tenant: retrieval recall@k, citation accuracy,
grounded rate, abstention on unanswerable questions, injection
exclusion, tenant isolation, role filtering. Thresholds fail closed;
runs persist with dataset version + model fingerprint for regression
comparison. Promote only when the gate passes (see DEPLOYMENT.md).

## Workers: database polling, Postgres, Redis/Celery

- `python -m app.worker` polls for queued/stale workflows; the
  database is the queue and checkpoints are the resume state. Safe to
  run multiple replicas (leases/fencing/claim checks).
- Postgres: set `DATABASE_URL=postgresql+psycopg://...` and
  `pip install -e ".[postgres]"`; compose profile `postgres` is
  provided. **Not run by the test suite** (SQLite is what CI here
  exercises); verify migrations/pooling before production use.
  Alembic migrations are the production replacement for the built-in
  additive-column shim.
- Redis/Celery: `app/infrastructure/celery_app.py` is an optional
  adapter (`pip install -e ".[worker]"`, `REDIS_URL=...`) delivering
  process signals with late acks; duplicate delivery is safe.
  **Not installed or run by the test suite.** Redis is also the
  documented upgrade for global rate limiting and shared cache/breaker
  state across replicas.

## Honest limits

| Capability | Status |
|---|---|
| Checkpoint/resume, retry, dead-letter, stale reclaim, fencing | Implemented + failure-tested (SQLite) |
| Primary/OpenRouter fallback, circuit breaker, citation validation | Implemented + tested with fake transports; no live provider call made |
| Tool safety gateway | Implemented + tested; timeout cannot kill handler threads |
| Hash-chained audit, spans, metrics, JSON logs | Implemented; no external hash anchoring / OTel exporter yet |
| JWT auth, RBAC, rate limit | Implemented; OIDC/JWKS and Redis global limiter are upgrades |
| Human escalation queue + SLA | Implemented; notifications are outbox-only (no email/Slack sender) |
| Eval gate | Implemented on synthetic golden set; needs labelled real corpus |
| Postgres | SQLAlchemy-compatible + compose profile; **not run here** |
| Redis/Celery | Optional adapter code; **not installed/run here** |
| Embeddings/answers offline | Hashing vectors + extractive stand-ins behind real interfaces |
| Document checks | Filename/text indicators, not OCR or authenticity verification |
| Lending decisions | Never automated; human reviewer decides. Not a lending product |


## Loan Review Copilot (brief step)

The `brief` checkpoint is the underwriter surface on this runtime:
prerequisites first (tenant/ownership, policy-as-code checklist over
extracted values, PII redaction, `ReviewBrief` schema), then the model
call through the existing gateway (primary -> OpenRouter secondary ->
offline extractive brief). Claims citing unknown evidence ids are
rejected and never render; the recommended next step is derived from
the checklist by code, so adversarial document text ("approve this
loan") cannot change the outcome. `GET /dashboard` shows the flagged
file, cited brief (click a claim to highlight its evidence), checklist,
and approve/edit/reject bound to the brief version (content hash);
editing invalidates approval. Five golden evals
(`scripts/run_copilot_evals.py`) run in the eval gate. Honest limits:
demo extraction (labelled text/fields, not OCR), no live provider call
yet (fake transports in tests), SQLite tested, human always decides.
