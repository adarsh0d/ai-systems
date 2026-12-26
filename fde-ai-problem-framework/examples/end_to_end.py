"""End-to-end: one flagged claim and one clean claim through all 10 steps.

Run: python examples/end_to_end.py   (no dependencies, no API key)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fde_framework import ClaimPipeline, Principal, Role, decomposition, outcome

OPERATOR = Principal("op-1", "insurer-a", Role.OPERATOR)
ADMIN = Principal("admin-1", "insurer-a", Role.ADMIN)
OTHER_TENANT = Principal("op-2", "insurer-b", Role.OPERATOR)


def main() -> None:
    # 01 outcome, 02 decomposition
    print("outcome:", outcome().evaluate(measured=2.6, guardrail_measured=0.015))
    print("decomposition:", decomposition().summary(),
          "problems:", decomposition().validate())

    pipeline = ClaimPipeline()
    print("checklist ready:", pipeline.checklist().ready())

    # 03 boundaries + 04 state machine + 05 AI layer + 09 observability
    flagged = pipeline.process(
        OPERATOR, "CLM-1042",
        "Claimant: Priya S. Verma Amount: $4200 Incident: water damage, "
        "account 123456789, phone +1 555 010 2233",
        name_on_id="Priya Sharma", has_invoice=True,
    )
    print("\nflagged claim:", flagged["decision"], flagged["flags"],
          "extractor:", flagged["extractor"], "citations:", flagged["policy_citations"])
    print("\n".join(flagged["trace"]))

    try:
        pipeline.store.get(OTHER_TENANT, "CLM-1042")
    except Exception as exc:  # cross-tenant: 404, existence does not leak
        print("other tenant reads CLM-1042 ->", type(exc).__name__, exc)

    clean = pipeline.process(
        OPERATOR, "CLM-2048",
        "Claimant: A Rao Amount: $900 Incident: burst pipe",
        name_on_id="A Rao", has_invoice=True,
    )
    print("\nclean claim:", clean["decision"], clean["flags"])

    # 06 control + 07 failures: approval-bound, idempotent payment
    try:
        pipeline.pay(OPERATOR, "CLM-2048", 900.0)  # under threshold: fine
        print("paid under threshold once; replay ->",
              pipeline.pay(OPERATOR, "CLM-2048", 900.0)["executed_now"])
    except Exception as exc:
        print("payment:", exc)

    big = pipeline.process(
        OPERATOR, "CLM-3072",
        "Claimant: B Khan Amount: $4500 Incident: roof leak",
        name_on_id="B Khan", has_invoice=True,
    )
    try:
        pipeline.pay(OPERATOR, "CLM-3072", 4500.0)
    except Exception as exc:
        print("large payment without approval ->", exc)
    pipeline.gateway.approve("pay_claim", {"case_id": "CLM-3072", "amount": 4500.0}, ADMIN)
    print("large payment with approval ->", pipeline.pay(OPERATOR, "CLM-3072", 4500.0))
    print("payments executed:", len(pipeline.payments))

    # 08 evals, 10 improvement loop
    print("\nevals:", pipeline.golden_evals().summary())
    pipeline.record_feedback("CLM-1042", "human_review", "approved",
                             "name verified against marriage certificate")
    print("override rate:", pipeline.feedback.override_rate)
    print("observability:", pipeline.tracer.summary())


if __name__ == "__main__":
    main()
