import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from examples.insurance_claim import check_claim
from fde_framework import (
    STEPS,
    Checklist,
    EvalCase,
    InvalidTransition,
    State,
    Workflow,
    run_evals,
)


def test_ten_steps_in_order():
    assert [s.number for s in STEPS] == list(range(1, 11))
    assert STEPS[0].title == "Understand the business outcome"
    assert STEPS[-1].title == "Close the improvement loop"


def test_checklist_blocks_until_evidence_complete():
    checklist = Checklist()
    assert not checklist.ready()
    assert 1 in checklist.missing()
    for step in STEPS:
        for item in step.evidence:
            checklist.provide(step.number, item)
    assert checklist.ready()


def test_checklist_rejects_unknown_evidence():
    with pytest.raises(ValueError):
        Checklist().provide(1, "vibes")


def test_invalid_transition_rejected():
    workflow = Workflow(tenant_id="t1", case_id="c1")
    with pytest.raises(InvalidTransition):
        workflow.transition(State.APPROVED)  # cannot skip validation


def test_failure_recovers_from_checkpoint():
    workflow = Workflow(tenant_id="t1", case_id="c1")
    workflow.transition(State.FAILED, "extraction timeout")
    workflow.transition(State.RECEIVED, "retry")
    workflow.transition(State.VALIDATED)
    assert workflow.state is State.VALIDATED
    assert all(workflow.correlation_id in line for line in workflow.trace())


def test_execute_once_never_repeats_side_effect():
    workflow = Workflow(tenant_id="t1", case_id="c1")
    calls = []
    assert workflow.execute_once("pay-1", lambda: calls.append(1))
    assert not workflow.execute_once("pay-1", lambda: calls.append(1))
    assert calls == [1]


def test_evals_require_exact_flags():
    cases = [
        EvalCase(
            "clean",
            {"name_on_form": "A Rao", "name_on_id": "A Rao",
             "claimed_amount": 900, "policy_limit": 5000, "has_invoice": True},
            frozenset(),
        ),
        EvalCase(
            "wrong expectation",
            {"name_on_form": "A Rao", "name_on_id": "A Rao",
             "claimed_amount": 900, "policy_limit": 5000, "has_invoice": True},
            frozenset({"name_mismatch"}),
        ),
    ]
    report = run_evals(cases, check_claim)
    assert report.passed == ["clean"]
    assert "wrong expectation" in report.failed


def test_judge_cannot_override_deterministic_failure():
    cases = [
        EvalCase(
            "mismatch",
            {"name_on_form": "A S Rao", "name_on_id": "A Rao",
             "claimed_amount": 900, "policy_limit": 5000, "has_invoice": True},
            frozenset(),
        )
    ]
    report = run_evals(cases, check_claim, judge=lambda payload, flags: True)
    assert report.passed == []
