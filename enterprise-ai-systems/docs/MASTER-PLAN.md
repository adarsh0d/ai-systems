# Building 30 AI Systems in 60 Seconds — Master Plan (Hybrid)

Public series: **Building 30 AI Systems in 60 Seconds** — each reel a
standalone, production-grade AI system titled
`BUILD A "[NAME]" AI IN 60 SECONDS`, business use case first, design,
code proof (model call shown where relevant), failure/test, conclusion.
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
| I | Video / LinkedIn plan | **60s reel only** (~130–150 words, see below) + LinkedIn angle |

## Reel format — 30 AI systems, 60 seconds each (hybrid, 2026-12-25)

Discovery algorithms reward completion; longer cuts underperform, and a
standalone system title is clearer and more searchable than a challenge
day. Every reel is **60 seconds hard cap, one standalone production-grade
system**: business hook 0–5s, design 5–15s, code proof 15–45s (model-call
code shown where a model is called; prerequisites before it, ingestion
separate), failure/test 45–55s, conclusion 55–60s. Thumbnail/title:
`BUILD A "[NAME]" AI IN 60 SECONDS`. Scope is cut, never compressed into
a rush — complex days are split into single-system days. Depth moves to
LinkedIn (trade-offs, numbers, limitations, silent flow animation) and
GitHub (full A–H, ADR). Full hybrid table (system name, business use
case, design/code proof, failure/test, LinkedIn/GitHub depth, platform
layer): [30-ai-systems-60-seconds.md](30-ai-systems-60-seconds.md),
mapped from [60-second-recalibration.md](60-second-recalibration.md).
Day 1 is reframed as BUILD A "TENANT-SAFE LOAN VAULT" AI IN 60 SECONDS
(loan file, not invoice — invoice already published); its earlier 60s
tenant-wall script (`videos/day-01/script-60s.md`) and 2:30 cut are
retained as assets only, not the reel.

## 30-day roadmap

Public titles are the standalone system names in
[30-ai-systems-60-seconds.md](30-ai-systems-60-seconds.md); the phases
below are the platform build order underneath. Phases are commitments;
exact day topics can move by a day when reality demands it, and any move
is recorded in the running record below.

### Week 1 — Foundation (Days 1–7)
- **Day 1 — Multi-tenant architecture foundation** ✅ built (this repo state)
- Day 2 — Identity hardening: OIDC-ready auth boundary, refresh/revocation, rate limits
- Day 3 — Ingestion service: document upload to object storage, virus/type checks, idempotency
- Day 4 — Invoice extraction v1: schema-first extraction with validation and confidence
- Day 5 — Deterministic validation rules engine (totals, tax, duplicates) — no LLM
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
  (https://youtube.com/shorts/Qmct3wk2AC4).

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
- 2026-12-25: GitHub rule — always push to `adarsh0d/ai-systems` only,
  this platform under `enterprise-ai-systems/`. The separate
  `enterprise-ai-systems` repo created earlier is superseded; do not push
  there again.

### Technical debt (known, deliberate)
- HMAC session tokens instead of OIDC (Day 2); no refresh/revocation yet.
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
