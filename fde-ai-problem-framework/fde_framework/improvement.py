"""Step 10 — Close the improvement loop.

Human overrides become feedback, feedback becomes golden eval cases, a
regression gate blocks releases that score worse than the current version,
and deployment is a canary with an automatic rollback rule — production
learning turns into safer releases instead of silent drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .evals import EvalCase, EvalReport, run_evals


@dataclass
class Feedback:
    case_id: str
    system_decision: str
    human_decision: str
    reason: str


@dataclass
class FeedbackStore:
    items: list[Feedback] = field(default_factory=list)

    def record(self, item: Feedback) -> None:
        self.items.append(item)

    @property
    def override_rate(self) -> float:
        if not self.items:
            return 0.0
        return sum(1 for i in self.items if i.system_decision != i.human_decision) / len(self.items)

    def to_eval_cases(self, payloads: dict[str, dict],
                      flags_by_decision: dict[str, set[str]]) -> list[EvalCase]:
        """Turn every human override into a regression case that must pass."""
        cases = []
        for item in self.items:
            if item.system_decision != item.human_decision and item.case_id in payloads:
                cases.append(EvalCase(
                    name=f"feedback-{item.case_id}",
                    payload=payloads[item.case_id],
                    expected_flags=frozenset(flags_by_decision[item.human_decision]),
                ))
        return cases


@dataclass
class VersionRegistry:
    """Prompt/model versions with the eval score each one shipped with."""

    versions: dict[str, float] = field(default_factory=dict)
    current: str | None = None

    def register(self, version: str, eval_score: float) -> None:
        self.versions[version] = eval_score
        if self.current is None:
            self.current = version

    def regression_gate(self, candidate: str, report: EvalReport) -> tuple[bool, str]:
        score = len(report.passed) / report.total if report.total else 0.0
        current_score = self.versions.get(self.current, 0.0) if self.current else 0.0
        if score < current_score:
            return False, (
                f"{candidate} scores {score:.2f}, below current "
                f"{self.current} at {current_score:.2f}: release blocked"
            )
        return True, f"{candidate} scores {score:.2f} >= {current_score:.2f}: gate passed"

    def promote(self, version: str) -> None:
        if version not in self.versions:
            raise ValueError(f"unknown version {version}")
        self.current = version


@dataclass
class Canary:
    """Controlled deployment: small traffic share, metric-guarded rollback."""

    candidate: str
    traffic_share: float = 0.05
    max_error_rate: float = 0.02
    rolled_back: bool = False

    def observe(self, requests: int, errors: int) -> str:
        if requests and errors / requests > self.max_error_rate:
            self.rolled_back = True
            self.traffic_share = 0.0
            return f"error rate {errors / requests:.1%} > {self.max_error_rate:.1%}: rolled back"
        return "healthy: canary continues"

    def expand(self, share: float) -> None:
        if self.rolled_back:
            raise ValueError("cannot expand a rolled-back canary")
        self.traffic_share = min(share, 1.0)
