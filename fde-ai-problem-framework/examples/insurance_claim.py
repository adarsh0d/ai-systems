"""Worked example: insurance claim intake through all 10 steps.

Run: python examples/insurance_claim.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fde_framework import STEPS, Checklist, EvalCase, State, Workflow, run_evals


def check_claim(payload: dict) -> set[str]:
    """Deterministic rules (step 2/6). The model extracts; code decides."""
    flags = set()
    if payload["name_on_form"] != payload["name_on_id"]:
        flags.add("name_mismatch")
    if payload["claimed_amount"] > payload["policy_limit"]:
        flags.add("over_policy_limit")
    if not payload["has_invoice"]:
        flags.add("missing_invoice")
    return flags


def main() -> None:
    # Steps 1-10: evidence before building.
    checklist = Checklist()
    for step in STEPS:
        for item in step.evidence:
            checklist.provide(step.number, item)
    print(checklist.report())
    print("ready to build:", checklist.ready())
    print()

    # Step 4/7/9: one claim through the state machine, traced.
    claim = Workflow(tenant_id="insurer-a", case_id="CLM-1042")
    claim.transition(State.VALIDATED, "identity + tenant checked")
    claim.transition(State.EXTRACTED, "model extracted form fields")
    flags = check_claim(
        {
            "name_on_form": "Priya S. Verma",
            "name_on_id": "Priya Sharma",
            "claimed_amount": 4200,
            "policy_limit": 5000,
            "has_invoice": True,
        }
    )
    claim.transition(State.CHECKED, f"flags={sorted(flags)}")
    claim.transition(State.HUMAN_REVIEW, "name mismatch needs a human")
    payments = []
    claim.execute_once("pay-CLM-1042", lambda: payments.append(4200))
    claim.execute_once("pay-CLM-1042", lambda: payments.append(4200))  # retry: no-op
    print("\n".join(claim.trace()))
    print("payments executed:", len(payments))
    print()

    # Step 8: golden cases must produce exact flags.
    cases = [
        EvalCase(
            "clean",
            {"name_on_form": "A Rao", "name_on_id": "A Rao",
             "claimed_amount": 900, "policy_limit": 5000, "has_invoice": True},
            frozenset(),
        ),
        EvalCase(
            "name mismatch",
            {"name_on_form": "A S Rao", "name_on_id": "A Rao",
             "claimed_amount": 900, "policy_limit": 5000, "has_invoice": True},
            frozenset({"name_mismatch"}),
        ),
        EvalCase(
            "over limit, no invoice",
            {"name_on_form": "A Rao", "name_on_id": "A Rao",
             "claimed_amount": 9000, "policy_limit": 5000, "has_invoice": False},
            frozenset({"over_policy_limit", "missing_invoice"}),
        ),
    ]
    report = run_evals(cases, check_claim)
    print(report.summary(), report.failed or "")


if __name__ == "__main__":
    main()
