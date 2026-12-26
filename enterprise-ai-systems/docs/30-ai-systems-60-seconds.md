# Building 30 AI Systems — Hybrid Plan (revised 2026-12-25)

**Decision (2026-12-25, revised same day): the public series is
“Building 30 AI Systems.” Complete cuts over a forced 60 seconds;
“IN 60 SECONDS” only when the complete cut fits.** Each reel is a standalone, production-grade AI system with a
clear business payoff — searchable, completable, and understandable without
watching any other day. Underneath, all 30 run on one connected
**Enterprise AI Operations Platform (EAOP)**: shared multi-tenant
foundation, three workflows (invoice/reconciliation, support/order,
loan/document), one stack adopted incrementally. The reel earns discovery;
LinkedIn and GitHub carry the enterprise depth (trade-offs, ADRs, numbers,
limitations) that proves FDE / Staff-level judgment.

Positioning unchanged: Forward Deployed Engineer | Enterprise AI |
Distributed Systems | AI Infrastructure | Kubernetes. Audience: existing
developers becoming AI developers and senior/FDE hiring audiences — never
beginner framing.

## Already done (do not remake as-is)

- **Invoice Validator** — published standalone (YouTube/Instagram/Threads/
  Facebook/LinkedIn, code in `adarsh0d/ai-systems/invoice-extractor`).
  Returns in this series only as platform-integrated, deeper angles
  (Days 4–6), never the same reel again.
- **Production-Grade AI Support Agent** — published standalone (long cut +
  2:29 Short, silent LinkedIn flow animation, code in
  `adarsh0d/ai-systems/support-agent-memory`). Returns only as new angles
  (Days 9, 12, 13), never the same reel again.
- **Exactly-once tool calling** — built earlier, shelved; lands properly
  at Day 13.
- **Tenant-Safe Loan Vault** and **Loan Document Checker** — published
  2026-12-25. **Session-Guarded Account** — supporting code, unpublished.

## Format — every system, complete cut (recent cuts 94–105s)

Thumbnail/title: **BUILD A "[NAME]" AI** (+ IN 60 SECONDS only if it fits)
(Montserrat ExtraBold, uniform white letters, quoted name, no icon/emoji,
no banner, no big numbers, headline in safe top margin, sharp legible
photo/screenshot of the thing working). Title on first screen. Voice 1
(Indian male calm). Captions burned in. Plain dollars. No series
numbering on the video unless Adarsh asks.

| Beat | Time | Job |
|------|------|-----|
| Business hook | 0–5s | Real user, real money/risk: who hurts and what failure costs. No intro. |
| Design | 5–15s | One light diagram, only boxes this system needs; each component one job. |
| Code proof | 15–45s | Typed code for the core, running. Model-call code shown on every day a model is called; tool calls and what results are checked against. |
| Failure / test | 45–55s | The attack, crash, duplicate, or eval that proves it. Evals shown concretely where relevant. |
| Conclusion | 55–60s | One-line engineering takeaway + code link / follow. |

Hard rules (from settled format, checked before every render):
- **Business use case first**, AI concept second. Production application,
  never a feature demo.
- **Design before implementation**, shown cleanly without patronising
  lines; each component does its own job.
- **Ingestion shown separately** from live API calls, and how the model
  later uses what was ingested.
- **Prerequisites before the model call**, in real run order: auth,
  ownership, Pydantic validation, PII redaction, idempotency as applicable.
- **Context before term**: plain problem/decision first, technical term
  named once with a small on-screen label.
- **Only technology the system needs**, with a reason before it appears.
  Deterministic software for deterministic rules; no LLM where rules win
  (say so on screen — that is the senior signal).
- **Scope is cut, never rushed.** Nothing important (especially the model
  call) is skipped to hit a duration; complete over 60 seconds.
- Standard production practices (ingestion, evals, guardrails,
  observability, reliability, testing, deployment/rollback) are tailored
  per system: the reel shows the ones this system proves; the full
  checklist with evidence lives in GitHub, trade-offs in LinkedIn.
- Duration checked against channel limits before publishing; 60s wording
  only while the cut is ≤60s.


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

## The 30 systems (original table; video order superseded by next-7 above)

Platform layer = what the system adds to / reuses from EAOP, so the series
compounds into one platform by Day 29 instead of 30 demos.
Stack (adopted only when a day needs it): Next.js/TypeScript ·
FastAPI/Pydantic · PostgreSQL · Redis · Kafka · Temporal · LangGraph ·
vLLM · Qdrant · MinIO/S3 · Docker · Kubernetes/Helm/KEDA/HPA ·
OpenTelemetry/Prometheus/Grafana · Pytest/Playwright/Locust ·
GitHub Actions. Budget ~$100/month, spend tracked, $0 so far.

| Day | Thumbnail title | Business use case / hook | Design → code proof (model call where relevant) | Failure / test | LinkedIn + GitHub depth | Platform layer / status |
|-----|-----------------|--------------------------|---------------------------------------------------|----------------|-------------------------|-------------------------|
| 1 | BUILD A "TENANT-SAFE LOAN VAULT" AI IN 60 SECONDS | Lender uploads a customer loan file — income, ID, bank statements. Another lender on the same platform must never open it. | Next.js → FastAPI → PostgreSQL; every query scoped to tenant in verified session, never frontend ID. Code: tenant-scoped query, spoofed `tenant_id` → 422 (`extra="forbid"`), RBAC viewer/operator/admin. No model yet — say why. | Other tenant reads/updates/deletes loan file → 404, existence does not leak; 20 tests. | Shared-schema vs schema-per-tenant, ADR-001, audit design. | EAOP foundation. Code built/tested; reel to render with loan framing. |
| 2 | BUILD A "SESSION-GUARDED ACCOUNT" AI IN 60 SECONDS | Attacker edits the customer ID in the browser and opens someone else's account. | Identity only from verified session; RBAC route guard code; OIDC-ready boundary. | Tampered token → 401; viewer tries delete → 403. | Token storage, refresh/revocation debt, httpOnly cookies. | Identity layer for all workflows. |
| 3 | BUILD A "DOCUMENT INGESTION" AI IN 60 SECONDS | Loan/invoice PDFs arrive twice, corrupt, or malicious — and downstream AI trusts them. | Ingestion separate from API calls: upload → MinIO/S3, type/virus check, checksum, idempotent document record. Show how later model steps read only ingested, checked docs. | Same file twice → one document; bad type rejected before storage. | Sync vs async ingestion, where Kafka enters (Day 24). | Ingestion layer. |
| 4 | BUILD A "SCHEMA-FIRST INVOICE EXTRACTOR" AI IN 60 SECONDS | AP team: model returned perfect JSON, total still wrong. (New angle — standalone Invoice Validator already published.) | Pydantic invoice schema + extraction **model-call code** (structured output, confidence per field), prerequisites first. | Messy invoice → fields + low-confidence flags routed to human. | Structured outputs give shape, validation gives trust; eval set. | Invoice workflow on EAOP. |
| 5 | BUILD A "DETERMINISTIC INVOICE VALIDATOR" AI IN 60 SECONDS | Finance pays a wrong total because an LLM “checked” arithmetic. | Rules engine: line totals, tax, duplicates — **zero model calls, on purpose**. Code typed, no LLM in path. | Wrong total / duplicate invoice rejected with reason codes. | Deterministic software for deterministic rules; cost saved. | Invoice workflow; builds on published validator. |
| 6 | BUILD A "PAYMENT RECONCILIATION" AI IN 60 SECONDS | 99 invoices match payments. The one that doesn't is the product. | PO/invoice/payment matcher + exception queue with evidence; model only assists exception explanation, code shown if called. | Mismatched payment → human queue with evidence pack. | Matching tolerances, exception UX, audit evidence. | Invoice workflow complete. |
| 7 | BUILD A "EVAL-GATED RELEASE" AI IN 60 SECONDS | “It worked in my demo” ships, then breaks on real invoices. | Golden-case eval written on screen (input, expected, assert) + OpenTelemetry trace of one request. | Failing golden case blocks release. | Eval design, latency budget, runbook. | Quality layer v1. |
| 8 | BUILD A "ORDER TOOL GATEWAY" AI IN 60 SECONDS | Support agent calls the order API; it hangs forever, customer waits. | Typed tool client: timeout, bounded retry, circuit breaker, fallback reply. | Order API stalls → breaker opens, customer gets honest fallback. | Integration-hub patterns, retry budgets. | Support workflow integration layer. |
| 9 | BUILD A "REFUND APPROVAL AGENT" AI IN 60 SECONDS | Model wants to refund $129. Who approved that? (New angle — support agent already published.) | LangGraph flow; **model tool-call code** proposes refund; backend validates schema/ownership/rules; human approval bound to exact payload. | Refund proposal without approval → blocked; approved → executes once. | Agent runtime boundaries; model never authorizes itself. | Support workflow agent layer. |
| 10 | BUILD A "POLICY SEARCH WITH CITATIONS" AI IN 60 SECONDS | Support bot answers policy questions confidently — from nowhere. | Qdrant hybrid search (BM25 + embeddings, rerank) over ingested policies; **model call** answers only from retrieved chunks with citations; permission-filtered retrieval. | Question with no source → “not found”, not hallucination; restricted doc never cited. | Chunking, reranking, recall measured not claimed. | Retrieval layer. |
| 11 | BUILD A "PII REDACTION GATEWAY" AI IN 60 SECONDS | Customer's phone/email sent to the LLM, logs, and tool responses. | Masking code before model call; same redaction in logs/tool outputs; injection defence + output validation. Prerequisites in run order. | Injection inside ticket text → blocked; PII absent from trace. | Redaction as security boundary, not prompt cleanup. | Guardrail layer. |
| 12 | BUILD A "STRUCTURED MEMORY" AI IN 60 SECONDS | Long support chat; bot forgets order and changed choice. (New angle.) | Canonical case state (order/problem/choice/status, version+source) separate from chat summary; **model call** gets verified facts + recent turns. | Choice changes refund→replacement → canonical state updates, summary cannot override. | Memory architecture, version/source on facts. | Support workflow memory. |
| 13 | BUILD A "EXACTLY-ONCE PAYMENT AGENT" AI IN 60 SECONDS | Crash + retry ships two replacements / charges twice. | Idempotency key claimed before execute, payload fingerprint, outbox, result replay; **tool-call code** checked against ledger. | Crash mid-flight + retry → one side effect, same result returned. | Exactly-once is a ledger, not a hope; fencing. | Reliability layer; earlier build lands here. |
| 14 | BUILD A "PROMPT RELEASE CONSOLE" AI IN 60 SECONDS | Prompt tweak breaks production; nobody notices until customers do. | Golden-set evals in CI; safety failures block merge; prompt versioning + rollback. | Regressed prompt → red gate, merge blocked. | Eval cost/latency budgets, gate thresholds. | Quality layer v2 / CI. |
| 15 | BUILD A "LOAN INTAKE CHECKER" AI IN 60 SECONDS | One missing document stalls a loan for weeks. | Checklist model + deterministic completeness rules over ingested docs; exact missing list to applicant. | Incomplete pack → precise missing items, no vague rejection. | Intake design, deterministic completeness. | Loan workflow intake. |
| 16 | BUILD A "LOAN DOCUMENT VERIFIER" AI IN 60 SECONDS | Name on ID ≠ name on payslip; income figures disagree. Model missed it. | Extraction **model call** per document, then deterministic cross-document field comparison code. | Mismatched income/name flagged with both sources shown. | Where LLM extraction ends and rules begin. | Loan workflow verification. |
| 17 | BUILD A "LOAN POLICY ENGINE" AI IN 60 SECONDS | LLM must never decide who gets a loan. | Eligibility policy as code, explainable reason codes; model only summarizes evidence for humans. | Borderline case → explainable decline reasons, reproducible. | Governance, adverse-action explainability. | Loan workflow decisioning. |
| 18 | BUILD A "DURABLE LOAN REVIEW" AI IN 60 SECONDS | Server crashes mid-review; loan application vanishes. | Temporal workflow: durable state, human signal, SLA timers, audit; worker code shown. | Kill worker mid-review → resumes, no duplicate side effects. | Durable execution vs queue + state table. | Workflow orchestration layer. |
| 19 | BUILD A "FRAUD SIGNAL DETECTOR" AI IN 60 SECONDS | Fraud flags everyone; precision 2%, team ignores alerts. | Rules + model assist scoring; precision/recall measured on labelled cases, thresholds tuned. | Seeded fraud caught, legitimate case passes. | Measuring assistive models honestly; no fabricated metrics. | Loan workflow risk. |
| 20 | BUILD A "EVIDENCE PACK" AI IN 60 SECONDS | Auditor asks why a loan was declined; you have chat logs. | Decision API + evidence export: inputs, extracted fields, policy reasons, approvals, traces. | One click → full decision trail, tenant-scoped. | Auditability as a product feature. | Governance layer. |
| 21 | BUILD A "TENANT ISOLATION AUDITOR" AI IN 60 SECONDS | I attacked my own platform's tenant wall. Here's what held. | Attack scripts against own API: IDOR, spoofed tenant, injection, PII leakage checks. | Spoof/IDOR/injection attempts fail; findings logged honestly. | Security review, secrets/PII map, honest gaps. | Security hardening. |
| 22 | BUILD A "LLM COST GATEWAY" AI IN 60 SECONDS | One tenant burns the whole model budget overnight. | Gateway routing, per-tenant quota/budget check before **model call**, cache, cheaper-model fallback / 429. | Tenant hits cap → routed down or 429, others unaffected. | Cost governance, provider abstraction. | LLM gateway layer. |
| 23 | BUILD A "vLLM INFERENCE SERVER" AI IN 60 SECONDS | Self-hosted inference: fast, or just cheap? | OpenAI-compatible vLLM endpoint **call code**; measured throughput/latency under load burst, method shown. | Load burst → tokens/sec and p95 measured live, not claimed. | Benchmark method, GPU cost vs API within $100/mo. | Inference layer. |
| 24 | BUILD A "ENTERPRISE EVENT BACKBONE" AI IN 60 SECONDS | Case updated; three downstream systems never knew. | Kafka producer/consumer, event contracts, idempotent consumers, dead-letter handling. | Poison event → DLQ, other events keep flowing. | Ordering, contracts, idempotent consumers. | Event layer. |
| 25 | BUILD A "KUBERNETES AI WORKER AUTOSCALER" AI IN 60 SECONDS | Queue spiked; pods didn't scale; customers waited. | Helm chart, probes, resource limits, KEDA scaling on queue depth; manifest + scale event shown. | Burst load → workers scale up, then drain cleanly. | Autoscaling signals, resource limits, rollback. | Deployment layer. |
| 26 | BUILD A "CHAOS-TESTED AI PLATFORM" AI IN 60 SECONDS | I killed the database mid-request. | Failure-injection script, measured recovery, runbook; load test with Locust. | Pod/DB kill → recovery time shown, no duplicate side effects. | Failure modes, honest limits. | Reliability proof. |
| 27 | BUILD A "NOISY-NEIGHBOUR QUOTA GUARD" AI IN 60 SECONDS | One tenant's batch job starves every other tenant. | Per-tenant quotas, priority scheduling, admission control/backpressure code. | Flood tenant throttled; other tenants' latency unaffected. | Fairness, backpressure, admission control. | Multi-tenancy at scale. |
| 28 | BUILD A "AI UNIT ECONOMICS DASHBOARD" AI IN 60 SECONDS | Each workflow costs how much, exactly — per invoice, case, loan? | Cost from traces (tokens, latency, infra) per workflow vs $100/month ceiling; real numbers only. | Dashboard shows cost per workflow; over-budget path flagged. | Build-vs-buy, where money actually goes. | Cost/observability layer. |
| 29 | BUILD A "ENTERPRISE AI OPERATIONS PLATFORM" AI IN 60 SECONDS | Invoice, support, loan — one foundation, live failure injected. | End-to-end demo across all three workflows; cross-workflow trace; crash injected. | All three workflows recover; no tenant leak, no duplicate side effect. | Platform reuse payoff, architecture review. | Capstone integration. |
| 30 | BUILD A "STAFF-LEVEL PLATFORM REVIEW" AI IN 60 SECONDS | 30 systems later, here's what was wrong. | ADR list + debt register + before/after architecture; what to rebuild, keep, delete. (Retrospective exception: review, not a new build.) | Debt items checked against Day 1 claims. | Staff-level reflection, next 30 days roadmap. | Portfolio close. |

## Publishing rules per channel

- **Reel (YouTube Shorts / Instagram / Threads / Facebook):** the 60s cut,
  thumbnail template above, caption adapted per channel, code link in description. Nothing publishes without Adarsh
  approving exact final video, thumbnail, title, caption, destination,
  timing.
- **LinkedIn:** enterprise depth. Short summary + silent animated flow
  (at least 2× speed, model-call stage included where relevant) as chosen
  for the support agent, or detailed post with CAPS-colon headings, no
  emojis, no “60 seconds”, no tutorial/series framing, no “key skills”
  lists — seasoned developer sharing engineering judgment for recruiters.
  Include honest limitations (e.g. labelled SQLite/Redis equivalents)
  instead of implying more than the code proves.
- **GitHub:** `adarsh0d/ai-systems` only, platform under `enterprise-ai-systems/`, runnable code, README
  with no short-video framing, architecture diagram, ADR, tests,
  benchmarks where relevant, known limitations. Push before publishing
  any reel that says “code below”.
- **WhatsApp:** YouTube link only, when Adarsh asks; never upload the video.
  **TikTok:** only if set up and approved.

## Running record (kept in MASTER-PLAN.md)

Milestones, decisions/ADRs, technical debt, limitations, benchmarks, and
cloud/model spending vs ~$100/month are recorded in
[MASTER-PLAN.md](MASTER-PLAN.md). No fabricated metrics; no
production-readiness claim without tests/benchmarks or a labelled
limitation.
