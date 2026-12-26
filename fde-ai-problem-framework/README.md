# FDE AI Problem Framework

How a Forward Deployed Engineer approaches an enterprise AI problem, as
runnable Python: a 10-step checklist that blocks the build until each step
has evidence, a checkpointed state machine with idempotent side effects, and
a golden-dataset eval harness where deterministic checks outrank any judge.

## The 10 steps

| # | Step | Question it answers |
| --- | --- | --- |
| 01 | Understand the business outcome | What exactly are we automating? What constitutes success? |
| 02 | Decompose the problem | Which steps require an LLM, which require deterministic code? |
| 03 | Establish boundaries | Identity, tenant isolation, authorization, data privacy |
| 04 | Design the state machine | States, transitions, checkpoints and recovery paths |
| 05 | Engineer the AI layer | Prompts, structured outputs, retrieval, model selection, context management |
| 06 | Control execution | Validate outputs, authorize tools, side effects, human approvals |
| 07 | Engineer failures | Retries, idempotency, timeouts, fallbacks, compensation, reconciliation |
| 08 | Measure quality | Deterministic tests, LLM judge, golden datasets, business metrics |
| 09 | Make it observable | Traces, logs, metrics, correlation IDs, cost and latency |
| 10 | Close the improvement loop | Feedback, regression evaluation, versioning, controlled deployment |

## Run it

```bash
python examples/insurance_claim.py   # worked example, no dependencies
python -m pytest tests -q            # 8 tests
```

The example walks an insurance claim through the checklist, the state
machine (received → validated → extracted → checked → human review), an
idempotent payment that a retry cannot repeat, and three golden eval cases
that must produce exact flags.

## Layout

- `fde_framework/checklist.py` — the 10 steps as data; `Checklist.ready()`
  is false until every step has its evidence
- `fde_framework/state_machine.py` — validated transitions, failure
  recovery from checkpoint, correlation-ID trace, claim-before-execute
  idempotency
- `fde_framework/evals.py` — exact-flag golden evals; an optional judge
  scores quality but never overrides a deterministic failure
- `examples/insurance_claim.py` — end-to-end worked example

## Design notes

- Deterministic software for deterministic rules; the model extracts and
  drafts, code decides, a human approves where risk demands it.
- A step without evidence is a gap, not a detail to fill in later. The
  checklist makes the gap visible before code exists.
- Failure is a state with a recovery path, not an exception that loses the
  case.
