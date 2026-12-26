# Building 30 AI Systems — Master Plan (Hybrid, revised 2026-12-25)

Public series: **Building 30 AI Systems** — each reel a standalone,
production-grade AI system titled `BUILD A "[NAME]" AI` (add
`IN 60 SECONDS` only when the complete cut fits), business use case first,
AI visibly doing business work in a dashboard, design, code typing proof
(model call shown), failure/test, conclusion.
Underneath, all 30 run on one connected **Enterprise AI Operations
Platform (EAOP)**: three enterprise workflows, shared foundation, built
in public over 30 days. LinkedIn/GitHub carry the enterprise depth.
Full hybrid plan with the 30-system table:
[30-ai-systems-60-seconds.md](30-ai-systems-60-seconds.md).
Positioning: Forward Deployed Engineer | Enterprise AI | Distributed Systems |
AI Infrastructure | Kubernetes. The point is engineering judgment: deterministic
software for deterministic rules, LLMs only where they add measurable value.

Already published standalone (return only as deeper platform angles, never
remade as-is): Invoice Validator and Production-Grade AI Support Agent.
Day 1 foundation code is built/tested; its reel is reframed as a
tenant-safe loan vault (invoice already used).

## The three workflows

1. **Invoice processing + reconciliation** — ingest invoices, extract and validate
   fields deterministically where possible, match against purchase orders/payments,
   route exceptions to humans with evidence.
2. **Support / order operations** — order-aware support with tool calling against
   real (simulated) order systems, guardrails, and escalation.
3. **Loan / document verification** — document intake, extraction, policy checks,
   and an auditable decision trail. The model never makes the credit decision alone.

## Target stack (adopted incrementally, only when a day needs it)

Next.js + TypeScript · FastAPI + Pydantic · PostgreSQL · Redis · Kafka ·
Temporal · LangGraph · vLLM · Qdrant · MinIO · Kubernetes + Helm + KEDA ·
OpenTelemetry. Budget ceiling: **~$100/month** total cloud/model spend.
Nothing is claimed production-ready without evidence: tests, benchmarks, or a
labelled limitation.

## Daily format (A–I, every day)

| # | Section | What it must contain |
|---|---------|----------------------|
| A | Business problem | Who hurts, what it costs, why now |
| B | Requirements | Functional + non-functional, explicit non-goals |
| C | Architecture | Diagram, components, data flow, contracts |
| D | Implementation | Runnable vertical slice, not a mock |
| E | Staff-level trade-offs | Alternatives considered, what was rejected and why |
| F | Testing | What is tested, what is not, how to run it |
| G | Acceptance criteria | Measurable, checkable, checked |
| H | GitHub deliverables | Code, README, diagram, ADR, tests, benchmarks, limitations |
| I | Video / LinkedIn plan | Complete reel (see below) + LinkedIn angle |

## Reel format — AI does visible business work (revised 2026-12-25)

Complete over a forced 60 seconds: recent 94-105s cuts were better.
Business hook, design, dashboard in use interleaved with code typing,
model-call code, prerequisites in run order, ingestion shown separately,
failure/test, conclusion. Narration synced per sentence to highlighted
code. No patronising lines. Scope is narrowed to one claim proved
completely, never compressed by skipping. Depth moves to LinkedIn/GitHub.

## Adopted next 7 AI systems (2026-12-25, supersedes foundation-first sequence)

Every video: **AI visibly does business work** in a dashboard, interleaved
with code typing, narration synced per sentence. Foundation (auth, tenant
isolation, ingestion, PII, idempotency) runs underneath and is shown in code
where it matters, never as the headline. No patronising lines (no "FastAPI
is only the server", no "no model call yet"). Complete cuts over a forced
60 seconds: drop "60 SECONDS" from title/thumbnail when longer, never skip
the model call or prerequisites. Code always in `adarsh0d/ai-systems` only
(`enterprise-ai-systems/` folder), pushed before publishing. WhatsApp gets
the YouTube link only, when Adarsh asks — never the video file.

Already done, do not remake: Invoice Validator, Support Agent,
Tenant-Safe Loan Vault, Loan Document Checker. Session-Guarded Account
stays unpublished as supporting code.

1. **Loan Review Copilot** — underwriter opens Priya's flagged file; model
   summarises evidence (payslip vs declared income, name mismatch, missing
   bank statement) into a review brief with source citations; deterministic
   policy code produces the checklist outcome; human approves next step.
   Shows model-call code, citation grounding, policy-as-code, audit trail.
2. **Refund Approval Agent** — customer asks for a $129 refund; model
   proposes via typed tool call; backend validates ownership/policy; human
   approves the exact payload before money moves.
3. **Policy Search with Citations** — retrieval over ingested policies
   (shown separately), model answers only from retrieved chunks with
   citations; no source means "not found", never a guess.
4. **Payment Reconciliation Exceptions** — 99 invoices match by rules; the
   mismatch lands in an exception queue where the model explains likely
   cause from evidence and drafts follow-up. Rules match, model explains.
5. **Structured Memory Support Case** — customer changes refund to
   replacement; canonical case state updates and cannot be overridden by
   chat summary; model replies from verified facts.
6. **Exactly-Once Payment Agent** — crash/retry must not ship twice;
   idempotency key claimed before execution, payload fingerprint, result
   replay, visible order dashboard, crash injected live.
7. **LLM Cost Gateway** — one tenant burns model budget; per-tenant quota
   before the model call, cheaper-model fallback, cost dashboard in plain
   dollars, real cost numbers only.

Removed as headlines: Days 2-3 foundation videos and zero-model Day 5;
their code remains platform support. Old loan intake/verifier (Days 15-16)
are covered by the Loan Document Checker, replaced by Loan Review Copilot.
Eval gates, PII redaction, observability and deployment stay as evidence
inside each system and on GitHub/LinkedIn, not standalone reels, until a
business workflow makes them visible. Public numbering stays off videos;
internal order is simply "next system".

## 30-day roadmap (platform underneath; next-7 above is the video order)


Public titles are the standalone system names in
[30-ai-systems-60-seconds.md](30-ai-systems-60-seconds.md); the phases
below are the platform build order underneath. Phases are commitments;
exact day topics can move by a day when reality demands it, and any move
is recorded in the running record below.

### Week 1 — Foundation (Days 1–7)
- **Day 1 — Multi-tenant architecture foundation** ✅ built (this repo state)
- Day 2 — Identity hardening (supporting code, unpublished): session revocation built
- Day 3 — Ingestion (supporting code inside Loan Document Checker, not a headline)
- Day 4 — Invoice extraction v1: schema-first extraction with validation and confidence
- Day 5 — Deterministic validation rules (inside systems, not a standalone headline)
- Day 6 — Reconciliation matching: PO/invoice/payment matching with exception queue
- Day 7 — Week 1 hardening: evals harness v1, observability (OTel traces), runbook

### Week 2 — Support / order operations (Days 8–14)
- Day 8 — Order system integration hub: typed tools, timeouts, retries, circuit breaker
- Day 9 — Support agent v1: LangGraph flow, tool calling, human escalation
- Day 10 — Retrieval: Qdrant indexing of policies/FAQs, hybrid search, citations
- Day 11 — Guardrails: PII redaction, prompt-injection defence, output validation
- Day 12 — Conversation memory + case linking to the Day 1 case model
- Day 13 — Exactly-once tool calling: idempotency keys, outbox, dedupe
- Day 14 — Evals: golden set, regression gate in CI, cost/latency budget report

### Week 3 — Loan / document verification (Days 15–21)
- Day 15 — Document verification intake: checklist model, completeness rules
- Day 16 — Extraction + cross-document consistency checks (deterministic first)
- Day 17 — Policy engine: eligibility rules as code, explainable outcomes
- Day 18 — Human review workflow: Temporal durable workflow, SLAs, audit trail
- Day 19 — Fraud/anomaly signals: rules + model assist, precision/recall measured
- Day 20 — Decision API + evidence pack export
- Day 21 — Security review: tenant isolation pen-test checklist, secrets, PII map

### Week 4 — Platform & scale (Days 22–30)
- Day 22 — LLM gateway: provider routing, budgets per tenant, caching, fallbacks
- Day 23 — Self-hosted inference: vLLM, throughput/latency benchmark (measured, not claimed)
- Day 24 — Kafka event backbone: case events, consumers, dead-letter handling
- Day 25 — Kubernetes: Helm chart, KEDA autoscaling on queue depth
- Day 26 — Load + chaos testing: measured limits, failure modes, runbooks
- Day 27 — Multi-tenancy at scale: noisy-neighbour controls, per-tenant quotas
- Day 28 — Cost engineering: unit economics per workflow vs the $100/month ceiling
- Day 29 — End-to-end demo: all three workflows on one platform, failure injection live
- Day 30 — Retrospective: architecture review, what a staff engineer would change, roadmap

## Running record

### Milestones
- Day 1: multi-tenant foundation vertical slice built and tested locally
  (auth, RBAC, tenant isolation, cases CRUD, audit, honest LLM placeholder).
  Tenant-safe loan vault cut published on YouTube 2026-12-25
  (https://youtube.com/shorts/Qmct3wk2AC4). Loan Document Checker
  published 2026-12-25 (https://youtube.com/shorts/8wY4C-EYuoU),
  code in ai-systems commit f526a1a.

### Decisions
- ADR-001: shared-schema multi-tenancy with `tenant_id` from session only;
  SQLite fallback and in-memory cache fallback, both labelled in `/health`.
- 2026-12-25: reels recalibrated to 60s only, one idea/day; detail to
  LinkedIn/GitHub. See `docs/60-second-recalibration.md`.
- 2026-12-25: hybrid framing adopted — “Building 30 AI Systems in 60
  Seconds”, standalone system per reel on the connected EAOP underneath;
  invoice/support already published, return only as deeper angles; Day 1
  reframed as tenant-safe loan vault. See
  `docs/30-ai-systems-60-seconds.md`.
- 2026-12-25: next-7 sequence adopted (Loan Review Copilot first);
  foundation/zero-model headlines removed, complete cuts over forced 60s,
  no patronising lines, WhatsApp link only when Adarsh asks.
- 2026-12-25: GitHub rule — always push to `adarsh0d/ai-systems` only,
  this platform under `enterprise-ai-systems/`. The separate
  `enterprise-ai-systems` repo created earlier is superseded; do not push
  there again.

### Technical debt (known, deliberate)
- HMAC session tokens instead of OIDC; session revocation built Day 2, refresh rotation pending.
- `create_all` instead of Alembic migrations (before first shared environment).
- Case list cache has 30s TTL; invalidation is prefix-delete, not event-driven.
- Demo users seeded with documented passwords — local only, must be disabled
  by an env flag before any non-local deployment.
- Frontend stores the token in `localStorage` (XSS exposure); move to
  httpOnly cookies with the Day 2 auth work.

### Limitations (honest, current)
- No LLM is configured; `/llm/chat` returns 501 by design.
- Postgres/Redis paths are wired via docker compose but were not run in this
  environment (no Docker available); local verification used the labelled
  SQLite + in-memory fallbacks.
- No load, security, or chaos results exist yet. No metrics are claimed.

### Benchmarks
- None yet. First benchmark lands with Day 7 (API latency) and Day 23 (vLLM).
  Results go in `docs/benchmarks/` with method and environment, or not at all.

### Cloud / model spending
- Budget ceiling: ~$100/month.
- **Spent so far: $0.** Everything to date runs locally.
