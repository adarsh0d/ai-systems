"""Golden-dataset evals (step 8): deterministic checks first, judge second.

A case passes only when the exact expected flags are produced. An optional
judge callable can score free-text quality, but it never overrides a failed
deterministic check.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class EvalCase:
    name: str
    payload: dict
    expected_flags: frozenset[str]


@dataclass
class EvalReport:
    passed: list[str] = field(default_factory=list)
    failed: dict[str, dict] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.passed) + len(self.failed)

    def summary(self) -> str:
        return f"{len(self.passed)}/{self.total} evals passed"


def run_evals(
    cases: list[EvalCase],
    check: Callable[[dict], set[str]],
    judge: Callable[[dict, set[str]], bool] | None = None,
) -> EvalReport:
    report = EvalReport()
    for case in cases:
        flags = check(case.payload)
        if flags != set(case.expected_flags):
            report.failed[case.name] = {
                "expected": sorted(case.expected_flags),
                "got": sorted(flags),
            }
            continue
        if judge is not None and not judge(case.payload, flags):
            report.failed[case.name] = {"expected": "judge pass", "got": "judge fail"}
            continue
        report.passed.append(case.name)
    return report
