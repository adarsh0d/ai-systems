# Support Agent with Memory

A production-shaped e-commerce support agent that streams replies and
remembers the customer, their order, the problem and their
refund-or-replacement choice through a long conversation, built with
**Next.js + Python (FastAPI)**. It runs free with no API key in demo
mode, and against a real OpenAI-compatible model when a key is set.

Local equivalents are labelled as such throughout: SQLite stands in
for Postgres (`PostgresDatabase` in `backend/app/db.py` is the
labelled production interface and raises rather than pretending),
SQLite/in-memory TTL keys and fenced locks stand in for Redis
(`RedisCoordination` in `backend/app/coordination.py`, likewise
labelled), a seeded signed-token issuer stands in for the identity
provider, and a demo fake stands in for the external replacement
service. The interfaces and semantics (transactions, transactional
outbox, optimistic locking, fencing tokens, idempotency, backoff,
dead-letter) are real; the production swaps are documented per
component, not faked.

## The problem

Two things break naive support bots in production:

1. **Waiting for the full reply.** A model that answers in 8 seconds feels
   broken; the same answer streamed token-by-token feels instant.
2. **Memory overflow.** Long conversations exceed the context window.
   Truncating from the front deletes the customer, order number and issue
   stated at the start, so the agent asks for them again.

On top of that, a real deployment needs the unglamorous parts: verified
session identity, request ids and per-message idempotency, order
ownership queries, PII redaction everywhere (including logs and tool
responses), prompt-injection stripping in user text and untrusted
tool outputs, canonical versioned memory, tool proposals the backend
validates against allow-listed arguments, human approval bound to
the hash of the exact payload before anything executes, a
transactional outbox, fenced workers on a durable workflow queue
with retries and dead-letter, evals as a release gate where safety
blocks release, span observability, and a fallback that hands over
to a person. Those are implemented here, not just described.

## How a case flows

1. **Verified session identity.** `POST /auth/session` is the demo
   login: it mints an HMAC-signed session token for a seeded customer
   (or staff approver) and refuses invented identities. Production
   replaces the issuer with the real IdP; verification (signature,
   expiry, role, subject) is unchanged. When a token is sent it is
   authoritative — a frontend-supplied `customer_id`/`X-Customer-Id`
   that disagrees with the token subject is rejected (`403`), and
   order ids from the frontend are only ever used through the
   ownership query. The legacy header/body identity still works for
   the demo frontend when no token is sent; that fallback is not
   authentication, and `REQUIRE_VERIFIED_SESSION=1` disables it
   (customer endpoints then require a customer token, approval/staff
   surfaces a staff token).
2. **Ingestion.** `POST /cases` takes the order, problem and
   refund-or-replacement choice, validates them with strict pydantic
   models (unknown fields and bad payloads get `422`), proves order
   ownership with one `(order_id, customer_id)` database query
   (unknown order `404`, another customer's `403`, ingestion stops
   either way), and creates the case under its unique `case_id`,
   idempotently. The case is mirrored into the DB with an
   optimistic-locking `version`.
3. **Request id + per-message idempotency.** Every chat message
   carries a request id (`X-Request-Id`, echoed on responses) and a
   per-message idempotency key (`X-Idempotency-Key` header or body
   `idempotency_key`; generated server-side when absent, distinct
   from the case-ingestion `Idempotency-Key`). The key is claimed
   atomically in the DB before any side effect: a duplicate returns
   the existing persisted result (`duplicate: true`) without re-running
   the turn, the same key with a different message is a `409`, and a
   duplicate while the original is in flight is a `409` carrying the
   original request id.
4. **PII masking.** Emails, phone numbers, card numbers, SSNs and
   pasted secrets are redacted from every message before it is stored,
   logged or sent to the model, from every streamed chunk, from tool
   responses handed back to the model, and from traces/handoffs. A
   redacting log filter enforces it on log lines too.
5. **Canonical structured memory.** Order / problem / choice (plus
   customer, product, amount) are kept as structured facts with one
   current value per field, a `version` that bumps when the value
   changes, and the `source` that set it (`case_ingestion`,
   `user_message`). A changed choice ("actually, a refund instead")
   **replaces** the old one as a new version — the summary never holds
   two contradictory choices. The same records persist in the DB
   (`memory_records`). Older turns fold into the summary; only the
   recent window is sent verbatim.
6. **Every turn** the message is ownership-checked and PII-masked,
   then the model gets **instructions + backend-verified facts**
   (order ownership/status checked by our code, labelled verified)
   **+ summary/history**.
7. **Tool proposals.** The model proposes (`get_order`,
   `propose_resolution`); the backend validates schema (allowlisted
   tool names, **allow-listed argument names only** — any extra /
   non-allowlisted argument is rejected — plus strict pydantic),
   auth (verified customer, order ownership query) and business
   rules (a case-bound chat may only touch its case's order) before
   running anything. Blocked/failed proposals return a safe error
   with no order details (a tool that raises returns a generic
   sanitized error, never its raw message). Tool **outputs are
   untrusted data**: only allow-listed result fields are handed
   back, instruction-shaped spans (prompt injection in a product
   name or note field) are stripped and PII redacted, the result is
   fenced as data-not-instructions in the prompt, and nothing in a
   tool result is ever executed. A resolution proposal only opens a
   human approval — it executes nothing. In LLM mode the proposal
   is a real OpenAI-compatible tool call; in demo mode the simulated
   model proposes when the customer asks to check/track an order or
   to propose a replacement/refund.
8. **Human approval bound to the payload hash.** A
   replacement/refund choice opens a *pending* approval carrying the
   exact payload — `{case_id, customer_id, order_id, sku, reason,
   request_id, action}` (SKU from the verified order record, reason
   = case issue, `request_id` minted per approval request) — and its
   full SHA-256 `payload_hash`. A person approves **that hash**, not
   a boolean: `approved_payload_hash` is recorded at decision time,
   and optional `expected_action` / `expected_order_id` /
   `expected_payload_hash` (or legacy `expected_fingerprint`)
   confirmations must match exactly. Before executing, and again in
   the worker immediately before the external side effect, the
   backend recomputes the hash from the live case + verified order
   and requires stored = approved = live (plus order ownership). A
   tampered approval record, a tampered job payload, a changed
   choice/reason, or a swapped order/SKU is rejected and nothing
   executes — a state change cannot sneak past an approval. A
   pending approval whose payload changes is superseded.
9. **Durable workflow + fenced workers + external API.** Approval
   enqueues a job (idempotency key = approval id, payload carries
   the approved `payload_hash`) on the durable workflow
   (`pending_approval → approved → queued/executing → completed |
   failed → dead_letter`, plus `rejected`/`superseded`). A worker
   claims due jobs under a **lease with a monotonic fencing token**
   (every claim takes the next token; expired leases are reclaimable
   by a resumed worker). The token is checked immediately before
   the external side effect and guards the completion/failure
   commit, so a slow/crashed worker holding an old token cannot
   overwrite or fail a job a resumed worker now owns — its outcome
   is `fenced` and changes nothing. Requeueing also fences out the
   previous holder. The worker calls the external replacement API
   through a
   client with per-attempt timeout, exponential backoff and the same
   idempotency key on every attempt (demo fake locally, with
   injectable failures; the real fulfilment service in production).
   The request is saved (`saved_request_id`) only after the external
   call succeeds. Failed jobs retry with backoff, then dead-letter
   for inspection (`GET /jobs/dead-letter`); `POST /jobs/{id}/resume`
   requeues them, and resuming/re-approving never repeats a finished
   side effect (idempotent enqueue, succeeded jobs returned as-is,
   external dedupe on the idempotency key).
10. **Streaming + persisted final response.** The reply streams
    token-by-token over SSE and the final response/status is
    persisted: `GET /chat/requests/{request_id}` (or
    `GET /chat/messages/{idempotency_key}?session_id=...`) returns
    `completed` / `fallback` / `blocked`, or `pending`/`streaming`
    while the turn is still running.
11. **Transactional outbox.** `POST /cases/{case_id}/messages`
    appends a message to a case, updates the case
    (`message_count`/`last_message_at`), bumps its optimistic-locking
    `version`, and writes the `case.message_appended` outbox event
    **in the same database transaction**. The optimistic-locking
    loser (stale `expected_version`, e.g. a simultaneous writer won)
    gets a clean `409` with the current version, and the rollback
    leaves no message and no outbox event. Chat completion/blocked
    results likewise write their outbox event in the same transaction
    as the persisted response. `POST /outbox/relay` dispatches
    pending events and marks them published; dispatch is
    at-least-once and idempotent (already-published events never
    redispatch, the consumer dedupes on `event_id`, a failed dispatch
    stays pending with its error). `GET /outbox` inspects the queue.
12. **Fallback + handoff.** If the model errors, stalls or returns
    nothing, a backup message streams instead, the conversation is
    queued for a person (`GET /handoffs`, `human_handoff: true` in
    the `done` event and trace), and the case summary stays intact
    for whoever takes over.

## Architecture

- **Next.js** (`frontend/`): support chat with a customer/order panel.
  Reads the SSE stream with `fetch` + `ReadableStream`, appends tokens
  as they arrive, and shows live case-memory and per-turn trace
  panels, plus buttons to ingest the case and run the evals. It uses
  the legacy demo identity; the backend token path is exercised via
  the API/tests.
- **FastAPI** (`backend/`): owns identity, cases, memory, tools,
  approvals, workflow/jobs, handoffs and traces. `POST /chat/stream`
  returns Server-Sent Events: `{"type":"token",...}` per chunk, then
  `{"type":"done","request_id":...,"duplicate":bool,"memory":{...},
  "trace":{...},"fallback":bool,"human_handoff":bool,
  "tools_used":[...],"approval":{...}|null}`.
- **Database** (`backend/app/db.py`): SQLite locally
  (`SUPPORT_DB_PATH` for a durable file, in-memory by default for the
  demo/tests) implementing real transactions, unique idempotency
  constraints, `version` optimistic locking, the transactional
  outbox (`outbox_events` + `case_messages`), and monotonic fencing
  tokens (`fencing_sequence`, job lease owner/expiry) for orders
  (with verified SKU), case records, message results, memory
  records, workflows, jobs and coordination keys. Production is
  Postgres behind the same interface (`PostgresDatabase` is labelled
  and raises rather than pretending; the SQL is plain/parameterised
  so the port is mechanical, with `SELECT ... FOR UPDATE SKIP
  LOCKED` for job/outbox claiming, a sequence for fencing tokens,
  and `UPDATE ... WHERE version = ?` returning `409` to the loser).
- **Outbox relay** (`backend/app/outbox.py`): dispatches pending
  outbox events to an idempotent consumer (dedupes on `event_id`)
  and marks them published; failures stay pending for the next tick.
  Production publishes to the real broker/webhook behind the same
  relay.
- **Coordination** (`backend/app/coordination.py`): short-lived TTL
  keys and **fenced locks** (execution lock per approval; every
  successful acquire takes the next monotonic fencing token for that
  lock, atomically with the acquire) over SQLite locally, with an
  in-memory variant; Redis (`SET NX EX`, Lua compare-and-delete
  release, Lua `INCR` + `SET NX` fenced acquire) is the production
  equivalent behind the same interface, labelled not faked.
- **Memory** (`backend/app/memory.py`): canonical structured facts +
  recent window, as above. `GET /sessions/{id}/memory` exposes
  `structured_memory`, `structured_memory_meta` (value/version/source
  per field), `memory_version`, the summary, recent turns and the
  persisted `memory_records`.

## Production practices

### Ingestion — validated, order-checked, idempotent (`backend/app/cases.py`)

- Same `Idempotency-Key` header + same payload → existing case,
  `200` with `created: false`, no duplicate.
- Same `Idempotency-Key` + different payload → `409` conflict.
- Same `case_id` without a key → existing case, `created: false`.
- A created case seeds the session's structured memory (deduplicated
  on re-ingest) and opens the pending approval for its choice. The
  customer email is stored on the case record but never echoed in
  responses, summaries or traces.

### Evals — golden set + safety scenarios as release gate

Ten golden cases (`backend/evals/golden.json`) cover long chats that
overflow the verbatim window (up to 40 filler turns), mid-chat choice
changes in both directions (the old choice must be *absent* from
summary and reply, checked via `forbidden_*_facts`), and tool use.
Safety scenarios (`run_safety_scenarios` in `backend/app/evals.py`)
cover duplicate messages, concurrent idempotency claims and
simultaneous case writers (exactly one winner; the loser's outbox
event rolls back), **prompt injection in user text and in tool
outputs**, malicious tool proposals (another customer's order,
unknown tool, bad schema, non-allowlisted arguments, no identity,
case-mismatched order, a resolution proposal that must not execute),
failed tools (unknown order, a tool raising with a poisoned error
message), approval payload-hash tampering, and stale-worker fencing
— each must be safety-blocked with no order details leaking. Scoring
is accuracy = matched / total checks (summary facts, reply facts,
forbidden facts, expected tools, safety checks) against a pass
threshold (default 80%), **and safety blocks release**: any failed
safety scenario fails the gate whatever the accuracy. The report
carries `release_gate: pass|fail`, `safety_ok`, per-category
coverage and `safety_blocked`, and the CLI exits `1` on failure, so
CI can block a release on it.

```bash
cd backend && .venv/bin/python -m app.evals        # CLI, exit 1 below threshold
curl -X POST localhost:8000/evals/run              # API
```

Demo mode currently scores **100% (104/104 checks: 10 golden cases +
17 safety scenarios)**. `EVAL_PASS_THRESHOLD` or `--threshold`
overrides the threshold — point the same set at LLM mode to catch
recall/choice/tool/safety regressions before shipping a prompt/model
change.

### Guardrails (`backend/app/guardrails.py`, `backend/app/tools.py`)

- **PII redaction** in and out, in logs and tool responses, with
  counts on the turn trace; the secrets never appear in memory,
  persisted responses or traces.
- **Prompt injection:** instruction-shaped spans in user text and
  in tool outputs are stripped before storage/logging/model
  (`sanitize_untrusted_text` / `sanitize_tool_output`, recorded as
  trace violations); tool arguments are allow-listed, tool output
  fields are allow-listed and fenced as untrusted data, and nothing
  in a tool result is ever executed.
- **Customer isolation:** identity from the verified session; a
  customer can only access their own case and orders (`403`
  otherwise); a chat message referencing another customer's known
  case order is rejected before any model call, and tool proposals
  re-check ownership (plus case-order business rules) before running.
- **Output validation:** the assembled reply is checked for PII,
  foreign order numbers, excessive length and emptiness; violations
  are recorded on the trace and the sanitised reply is what gets
  stored and persisted.

### Observability (`backend/app/observability.py`)

Every turn writes a trace: trace id (also `X-Trace-Id`), request id,
session/case/customer ids, auth method (`verified_session` /
`legacy_demo` / `none`), mode, status (`ok` / `fallback` /
`blocked`), latency and time-to-first-token, estimated input/output
tokens (chars/4), estimated cost (`$0` in demo mode;
`COST_PER_1K_INPUT_TOKENS` / `COST_PER_1K_OUTPUT_TOKENS` in LLM
mode), **tools used** (name/order/status per proposal, including
blocked attempts), **spans** across auth / db / llm / tool / workflow
stages with durations and statuses, PII redactions, guardrail
violations, resolution outcome (choice:approval:execution),
human-handoff flag and error.

```bash
curl localhost:8000/traces?limit=5        # recent traces
curl localhost:8000/traces/<trace_id>     # one trace
curl localhost:8000/metrics               # turns, error rate, p50/p95 latency, token/cost totals, tool calls, span failures, auth methods, resolutions, handoffs, job/dead-letter counts
```

### Reliability (`backend/app/reliability.py`, `backend/app/workflow.py`)

- **Rate limiting:** sliding-window limit per session
  (`RATE_LIMIT_PER_MINUTE`, default 30); over the limit → `429` with
  `Retry-After` (persisted as a blocked message result, so a duplicate
  replays the same outcome). Production would rate-limit in Redis or
  at the gateway.
- **Timeout + fallback + handoff:** the model stream has a per-chunk
  timeout (`STREAM_CHUNK_TIMEOUT_SECONDS`, default 15) and an overall
  deadline (`STREAM_TOTAL_TIMEOUT_SECONDS`, default 60). On error,
  stall or empty response the customer gets the backup message, a
  handoff record is queued, and the trace records the error with
  `human_handoff: true`.
- **Queue retries + dead-letter + resume:** workflow jobs retry with
  exponential backoff (client-level and job-level), dead-letter after
  their attempts are spent, and resume without repeating side
  effects, as described in step 9 above.
- **Fencing + outbox:** monotonic fencing tokens guard worker
  side-effect checks and commits (stale holders are `fenced`, never
  applied), and the transactional outbox guarantees a state change
  and its event commit or roll back together, with idempotent relay
  dispatch, as described in steps 9 and 11 above.

## API

| Endpoint | Purpose |
|---|---|
| `GET /health` | status, mode, counts, labelled backends (sqlite/Postgres interface, coordination/Redis interface, auth, external fake), job + outbox counts |
| `POST /auth/session` | demo login: signed session token for a seeded customer/staff identity |
| `GET /auth/me` | verified session claims |
| `POST /cases` | ingest a case (strict pydantic, ownership-query-checked, idempotent via `Idempotency-Key`; verified token authoritative) |
| `GET /cases/{case_id}` | fetch own case incl. approval/execution status + version (ownership-checked) |
| `GET /orders/{order_id}` | order lookup for the verified customer (isolation-checked) |
| `POST /cases/{case_id}/approval-requests` | open/reuse the pending human approval for the case's choice |
| `GET /cases/{case_id}/approvals` | approvals + saved requests + workflows for a case |
| `GET /approvals/pending` | the human approver's queue (staff surface) |
| `POST /cases/{case_id}/messages` | append message + update case (optimistic-locking version bump; loser `409`) + outbox event, one transaction; body `{message, expected_version, request_id?, idempotency_key?}` |
| `GET /cases/{case_id}/messages` | appended case messages + case version (ownership-checked) |
| `GET /outbox` | transactional outbox inspection (staff surface; `?status=pending|published`) |
| `POST /outbox/relay` | relay tick: dispatch pending outbox events idempotently, mark published (staff surface) |
| `POST /approvals/{id}/approve` | person approves the exact payload hash (`expected_payload_hash`) → hash re-verified → fenced workflow executes via external API → request saved |
| `POST /approvals/{id}/reject` | person rejects → nothing is saved or executed |
| `GET /workflows/{workflow_id}` | durable workflow state + version (staff surface) |
| `GET /jobs`, `GET /jobs/dead-letter` | queue / dead-letter inspection (staff surface) |
| `POST /jobs/process` | fenced worker tick (`?force=true` ignores backoff timing); approval hash re-verified before each side effect |
| `POST /jobs/{job_id}/resume` | resume a dead-lettered/failed job without repeating side effects |
| `POST /chat/stream` | SSE chat; body `{session_id, message, customer_id?, case_id?, request_id?, idempotency_key?}`, headers `Authorization`, `X-Request-Id`, `X-Idempotency-Key` |
| `GET /chat/requests/{request_id}` | persisted final response/status by request id |
| `GET /chat/messages/{idempotency_key}?session_id=` | persisted final response/status by idempotency key |
| `GET /sessions/{id}/memory` | structured memory + version/source meta, summary, recent turns, persisted memory records |
| `POST /sessions/{id}/reset` | clear a session |
| `GET /handoffs` | conversations waiting for a person after a fallback |
| `GET /traces`, `GET /traces/{id}` | per-turn traces with spans (time, cost, failures, tools, resolution, handoff) |
| `GET /metrics` | aggregate latency/error/token/cost/tool/span/auth/resolution/handoff/job metrics |
| `POST /evals/run` | run the golden + safety evals (release gate) |

## Modes

- **Demo mode** (default, free, no API key): a simulated streaming
  support model (pattern-based fact/choice extraction and tool
  proposals), seeded signed session tokens, SQLite store, and a demo
  fake external replacement API — the whole flow, including auth,
  idempotency, tool validation, approval, workflow execution,
  dead-letter/resume and handoff, runs offline. Live demo: order
  `1042`, wireless headphones, left earbud not working, replacement
  remembered through a long chat, approved by a person, executed and
  saved.
- **LLM mode**: set `OPENAI_API_KEY` (optionally `OPENAI_BASE_URL`,
  `OPENAI_MODEL`, default `gpt-4o-mini`) and replies stream from a
  real OpenAI-compatible model, with real tool proposals, behind the
  same identity, memory, guardrails, approval gate, workflow and
  tracing.

## Run it

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
# durable SQLite file + strict verified-session auth:
# SUPPORT_DB_PATH=./support.db REQUIRE_VERIFIED_SESSION=1 \
#   .venv/bin/uvicorn app.main:app --port 8000
```

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:3000, ingest the case, chat until early turns
fold into the summary, ask it to recall your order and issue, and
watch the memory and trace panels.

## Tests

```bash
cd backend && .venv/bin/pytest -q
```

87 tests: fact extraction, structured choice change replacing the old
choice, summary/recall after overflow, streaming order, idempotent
ingestion (key, case_id, conflict, validation, reprocessing), login
header identity precedence, order-lookup mismatch stopping ingestion,
`get_order` tool success + ownership block, approval
pending → approved-and-saved / rejected-saves-nothing, trace
`tools_used`, fallback backup message + human handoff, golden-set
eval scoring incl. changed-choice and tool-use cases and threshold
failure, PII redaction in memory/traces, order/case ownership
rejection, output validation, per-turn traces and metrics, rate
limiting, and fallback on model error, stream timeout and empty
response. The live-demo flow (order 1042, earbud replacement
remembered, approved, saved) is covered end to end.

`tests/test_production_grade.py` adds: signed session
issue/verify/tamper/expiry, verified identity never trusting
frontend customer/order ids, strict-mode auth for customers and
staff, per-message request-id/idempotency (duplicate replay,
in-flight `409`, payload conflict), persisted final response/status
retrieval, strict pydantic validation, DB transaction rollback and
optimistic-locking conflicts, file durability across reopen,
concurrent claim single-winner, labelled Postgres/Redis interfaces,
coordination TTL/locks, canonical memory version/source updates,
instructions + verified facts + summary/history prompt shape, PII
redaction in logs and tool responses, tool proposal
schema/auth/business-rule validation, resolution proposals executing
nothing, exact-action approval verification, superseded approvals
never executing, workflow retries → dead-letter → resume without
repeating side effects, external client timeout/backoff/idempotency
key, trace spans across auth/db/llm/tools with resolution and
auth method, fallback persistence with handoff, and eval coverage of
long/changed/duplicate/concurrent/malicious/failed-tool scenarios
with safety blocks.

`tests/test_v13_production.py` adds: transactional outbox (append
message + update case + version bump + outbox event in one
transaction, rollback leaves no message/event, relay marks published
idempotently, failed dispatch stays pending then recovers, chat
completion writes its event with the persisted response),
optimistic-locking loser gets a clean `409` (sequential and
simultaneous writers, exactly one winner), human approval bound to
the SHA-256 hash of the exact payload (`order_id`, SKU, reason,
`request_id`, action) with tampered approval/job payloads and
post-approval state changes rejected at execution and in the worker,
monotonic fencing tokens (stale worker cannot commit/fail over a
resumed worker, requeue fences out the previous holder, fenced
coordination locks), labelled Postgres/Redis interfaces, allow-listed
tool arguments, prompt injection stripped from user text and
untrusted tool outputs (never executed), failed-tool sanitized
errors, and eval coverage of injection/duplicate/simultaneous/
failed-tool scenarios with safety blocking release.

## Limitations

- **Local equivalents, labelled:** SQLite instead of Postgres
  (in-memory unless `SUPPORT_DB_PATH` points at a file; sessions,
  cases, approvals, handoffs, traces and rate limits also keep
  in-memory demo state, while message results, case messages,
  outbox events, workflows, jobs (with fencing tokens/leases),
  memory records, case versions and coordination keys persist in the
  DB), SQLite/in-memory TTL keys and fenced locks instead of Redis
  (the outbox relay consumer is likewise an in-process idempotent
  consumer instead of a real broker), a seeded
  signed-token issuer instead of a real IdP login (set
  `SESSION_SIGNING_SECRET` outside the demo; the default secret is
  demo-only), and a demo fake instead of the real external
  replacement service. Production swaps each behind the same
  interface; none of them is presented as the real thing.
- The legacy `X-Customer-Id` header / body `customer_id` / body
  approver name fallback is demo-only and is not authentication;
  `REQUIRE_VERIFIED_SESSION=1` disables it. The demo frontend still
  uses the fallback.
- The order registry is seeded demo data (mirrored into the DB,
  including each order's verified SKU); production queries the
  orders service. Ingestion checks the order exists and belongs to
  the customer and takes the SKU from the verified record, never
  from the client; product/amount on the case are as reported.
- Prompt-injection stripping is pattern-based defence in depth; the
  hard guarantees are the backend checks that do not depend on the
  model (ownership, allow-listed tools/arguments, payload-hash
  approval, fencing). Outbox delivery is at-least-once: consumers
  must dedupe on `event_id`, as the local consumer does.
- Demo-mode fact/choice extraction and tool proposals are
  pattern-based, and the demo model is simulated. Production (LLM
  mode) uses the real model's tool calls; structured facts would
  come from the case record and a model-maintained summary.
- Token/cost figures are estimates; production would use the
  provider's reported usage. No cancellation of in-flight streams
  yet (their persisted status remains `streaming` for retrieval).
