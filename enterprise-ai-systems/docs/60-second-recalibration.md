# 30-Day Challenge — Recalibrated for 60-Second Reels Only

> **Superseded in framing (2026-12-25) by the hybrid plan:**
> [30-ai-systems-60-seconds.md](30-ai-systems-60-seconds.md) — “Building
> 30 AI Systems in 60 Seconds”, each day a standalone system titled
> `BUILD A "[NAME]" AI IN 60 SECONDS` on the connected EAOP underneath.
> The 60s format/rules and day mapping below remain the source the hybrid
> table was mapped from; Day 1 is reframed there around a loan file
> (invoice already published), and invoice/support return only as deeper
> angles.

**Rule change (2026-12-25): every reel is 60 seconds. No exceptions, no
2:30 cuts.** YouTube/Instagram discovery rewards completion rate; a complete
2:30 explainer loses to a sharp 60s clip. Depth does not disappear — it moves
to the LinkedIn post and the GitHub README/ADR, where senior readers actually
read. The reel earns the click; LinkedIn/GitHub earn the credibility.

## The 60-second format (every day, ~130–150 spoken words)

| Beat | Time | Job |
|------|------|-----|
| Hook | 0–3s | One concrete failure/cost. No intro, no "hey guys". |
| Design | 3–13s | One diagram, only the boxes this idea needs. |
| Code / proof | 13–48s | Typed code for the ONE core concept + it running. |
| Test / failure | 48–57s | The test, attack, or failure case that proves it. |
| Conclusion | 57–60s | One-line takeaway + code link / follow. |

Hard rules:
- **One sharp idea per day.** If a day needs two ideas, it becomes two days
  (or the second idea moves to LinkedIn). Complex original days are split
  below — e.g. ingestion, extraction, validation are separate reels.
- **Context before term, term once, small label.** Prerequisites before the
  model call, always in real run order. Model-call code shown on any day a
  model is called. Ingestion shown separately from live API calls.
- **Nothing important skipped by compression** — instead, scope is cut.
  A 60s reel about one thing done completely beats 15 concepts rushed.
- Title on first screen, captions burned in, voice 1, thumbnail template
  unchanged, duration wording dropped from thumbnail/title.
- Daily A–I plan stays, but section I is now this 60s script; sections
  A–H detail lives in GitHub (README/ADR) and the LinkedIn post carries
  the trade-offs, numbers, and limitations the reel cannot.

## Recalibrated 30-day table

Platform stays connected: one Enterprise AI Operations Platform, three
workflows (invoice/reconciliation, support/order, loan/document), shared
foundation. Stack adopted only when a day needs it. Budget ~$100/month,
spend tracked, $0 so far.

| Day | Title (one idea) | Hook (0–3s) | Core concept | Code proof on screen | Demo / failure | LinkedIn angle |
|-----|------------------|-------------|--------------|----------------------|----------------|----------------|
| 1 | The Tenant Wall | "Globex can see Acme's invoice. You're done." | Tenant isolation from session, cross-tenant = 404 | Tenant-scoped query + spoofed `tenant_id` → 422 | Globex reads Acme case → 404; 20 tests | Shared-schema vs schema-per-tenant trade-off, ADR-001 |
| 2 | Never Trust the Frontend ID | "Your frontend sent the customer ID. Attacker thanks you." | Auth boundary: identity from verified session only | Session verify + RBAC route guard | Tampered token / viewer deletes → 403 | OIDC-ready boundary, token storage, revocation debt |
| 3 | Ingestion Is Not an API Call | "Uploading a PDF is not ingestion." | Ingestion pipeline: store, type/virus check, idempotent record | Upload → MinIO/S3 + checksum + dedupe key | Same file twice → one document | Sync vs async ingestion, where Kafka enters later |
| 4 | Extract With a Schema, Not Hope | "The model returned perfect JSON. Total was still wrong." | Schema-first invoice extraction + confidence | Pydantic invoice schema + extraction call | Messy invoice → fields + low-confidence flags | Structured outputs give shape, validation gives trust |
| 5 | Deterministic Rules, No LLM | "Don't ask an LLM if 2+2=4." | Validation rules engine: totals, tax, duplicates | Rules code, zero model calls | Wrong total / duplicate invoice rejected | Deterministic software for deterministic rules |
| 6 | Reconciliation Exceptions | "99 invoices match. One doesn't. That's the product." | PO/invoice/payment matching + exception queue | Matcher + exception record with evidence | Mismatched payment routed to human | Matching tolerances, exception UX, audit evidence |
| 7 | Prove It With Evals | "It worked in my demo. Ship it? No." | Evals harness v1 + OTel trace on one request | Golden case assert + trace view | Failing case blocks release | Eval design, latency budget, runbook |
| 8 | Tools With Timeouts | "Your agent called the order API. It hung forever." | Typed tool client: timeout, retry, circuit breaker | Tool wrapper code | Order API stalls → breaker opens, fallback | Integration hub patterns, retry budgets |
| 9 | Model Proposes, Backend Decides | "The model wanted a refund. Who approved it?" | LangGraph support flow + tool gating + escalation | Model tool-call code + backend validation | Refund proposal → human approval gate | Agent runtime boundaries, never self-authorize |
| 10 | Search That Cites | "The bot answered confidently. From nowhere." | Qdrant hybrid retrieval (BM25 + embeddings) + citations | Index + hybrid query code | Policy question → cited answer | Chunking, reranking, recall measured not claimed |
| 11 | Redact Before the Model | "You sent the customer's phone number to the LLM." | PII redaction + injection defence + output validation | Masking code before model call | Injection in ticket text → blocked | Redaction as security boundary, logs/tools too |
| 12 | Structured Memory, Not Summaries | "Long chat. Bot forgot the order. Again." | Canonical case state vs chat summary | Facts table update on changed choice | Choice changes refund→replacement, state updates | Memory architecture, version/source on facts |
| 13 | Exactly-Once Tool Calling | "Retry shipped two replacements." | Idempotency key + outbox + dedupe | Key claim-before-execute code | Crash + retry → one replacement | Exactly-once is a ledger, not a hope |
| 14 | Release Gate in CI | "Prompt tweak broke production. Nobody noticed." | Golden-set evals in CI, safety blocks release | CI eval run, red gate | Regressed prompt → merge blocked | Eval cost/latency budgets, gate thresholds |
| 15 | Loan Intake Checklist | "Missing one document. Loan stalls for weeks." | Document checklist + completeness rules | Checklist model + completeness check | Incomplete pack → exact missing list | Intake design, deterministic completeness |
| 16 | Cross-Document Consistency | "Name on ID ≠ name on payslip. Model missed it." | Extraction + deterministic cross-checks | Field comparison code | Mismatched income figures flagged | Where LLM extraction ends, rules begin |
| 17 | Policy as Code | "The LLM does not decide who gets a loan." | Eligibility policy engine, explainable outcomes | Policy rules + reason codes | Borderline case → explainable decline reasons | Governance, adverse-action explainability |
| 18 | Durable Human Review | "Server crashed. Loan review vanished." | Temporal workflow: SLA, resume, audit | Workflow + signal code | Kill worker mid-review → resumes | Durable execution vs queue+state table |
| 19 | Fraud Signals, Measured | "Fraud model flagged everyone. Precision: 2%." | Rules + model assist, precision/recall | Signal scoring code | Seeded fraud case caught, legit passes | Measuring assistive models honestly |
| 20 | Evidence Pack API | "Auditor asks why. You have chat logs." | Decision API + evidence export | Evidence pack endpoint | One click → full decision trail | Auditability as a product feature |
| 21 | Pen-Test Your Own Platform | "I attacked my own tenant wall. Here's what held." | Isolation pen-test checklist, secrets, PII map | Attack scripts against own API | Spoof/IDOR/injection attempts fail | Security review findings, honest gaps |
| 22 | LLM Gateway Budgets | "One tenant burned your whole model budget." | Gateway routing, per-tenant quota, cache, fallback | Routing + budget check code | Tenant hits cap → cheaper model / 429 | Cost governance, provider abstraction |
| 23 | vLLM, Benchmarked | "Self-hosted inference: fast or just cheap?" | vLLM serving + measured throughput/latency | OpenAI-compatible endpoint call | Load burst → tokens/sec measured live | Benchmark method, GPU cost vs API at $100/mo |
| 24 | Kafka Event Backbone | "Case updated. Three systems didn't know." | Case events, consumers, dead-letter | Producer/consumer + DLQ code | Poison event → DLQ, others flow | Event contracts, ordering, idempotent consumers |
| 25 | Kubernetes + KEDA | "Queue spiked. Pods didn't." | Helm chart, probes, KEDA queue autoscaling | Manifest + scale event | Burst load → workers scale, drain | Resource limits, autoscaling signals |
| 26 | Chaos Day | "I killed the database mid-request." | Load + chaos: measured limits, recovery | Failure injection script | Pod/DB kill → recovery time shown | Failure modes, runbooks, honest limits |
| 27 | Noisy Neighbour | "One tenant's batch job starved everyone." | Per-tenant quotas + priority scheduling | Quota enforcement code | Flood tenant throttled, others unaffected | Fairness, backpressure, admission control |
| 28 | Unit Economics | "Each workflow costs how much, exactly?" | Cost per invoice/case/loan vs $100 ceiling | Cost dashboard from traces | Real numbers per workflow shown | Build-vs-buy, where the money actually goes |
| 29 | All Three, One Platform | "Invoice, support, loan. One foundation." | End-to-end demo + live failure injection | Cross-workflow trace | Crash injected, all three recover | Platform reuse payoff, architecture review |
| 30 | What I'd Change | "30 days later, here's what was wrong." | Retrospective: decisions, debt, roadmap | ADR list + debt register | Before/after architecture | Staff-level reflection, next 30 days |

## What changed vs the previous plan

- Duration: 60–90s (and the 2:30 Day 1 cut) → **60s hard cap**, ~130–150 words.
- Each day narrowed to one idea; multi-concept days split across the table
  above (e.g. old "ingestion + extraction + validation" is now Days 3/4/5).
- Detail moved, not deleted: LinkedIn post = trade-offs/numbers/limitations;
  GitHub = A–H in full. Reel = hook, design, code proof, failure, takeaway.
- Day 1's built system is unchanged; only its reel is recut (tenant-wall
  focus, script in `videos/day-01/script-60s.md`). The 2:30 cut is kept as
  a long-form asset, not the reel.
- Publishing check before every post: duration ≤60s, model call shown if a
  model is called, prerequisites in run order, captions match script.
