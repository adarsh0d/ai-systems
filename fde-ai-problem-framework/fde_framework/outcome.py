"""Step 01 — Understand the business outcome.

An FDE engagement starts with a number, not a model. ``BusinessOutcome``
forces the four facts that decide whether the system was worth building:
who owns the workflow, what is automated, the baseline, and the target.
``evaluate`` then compares a measured result against that target so
"success" is checked in code, not argued in a meeting.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Metric:
    """One measurable business metric, e.g. handling time in minutes."""

    name: str
    unit: str
    baseline: float
    target: float
    lower_is_better: bool = True

    def improvement(self, measured: float) -> float:
        """Fraction of the baseline-to-target gap that was closed.

        1.0 means the target was hit exactly, >1.0 means it was beaten,
        0.0 means no movement from baseline, negative means regression.
        """
        gap = self.baseline - self.target if self.lower_is_better else self.target - self.baseline
        if gap == 0:
            raise ValueError("baseline and target must differ")
        moved = self.baseline - measured if self.lower_is_better else measured - self.baseline
        return moved / gap

    def met(self, measured: float) -> bool:
        return measured <= self.target if self.lower_is_better else measured >= self.target


@dataclass(frozen=True)
class BusinessOutcome:
    workflow_owner: str
    automated_work: str
    metric: Metric
    guardrail: Metric | None = None  # e.g. error rate must not get worse

    def __post_init__(self) -> None:
        if not self.workflow_owner.strip():
            raise ValueError("a named workflow owner is required")
        if not self.automated_work.strip():
            raise ValueError("state exactly what is being automated")

    def evaluate(self, measured: float, guardrail_measured: float | None = None) -> dict:
        result = {
            "metric": self.metric.name,
            "baseline": self.metric.baseline,
            "target": self.metric.target,
            "measured": measured,
            "gap_closed": round(self.metric.improvement(measured), 3),
            "target_met": self.metric.met(measured),
        }
        if self.guardrail is not None:
            if guardrail_measured is None:
                raise ValueError(f"guardrail {self.guardrail.name!r} must be measured too")
            result["guardrail"] = self.guardrail.name
            result["guardrail_held"] = self.guardrail.met(guardrail_measured)
            result["success"] = result["target_met"] and result["guardrail_held"]
        else:
            result["success"] = result["target_met"]
        return result
