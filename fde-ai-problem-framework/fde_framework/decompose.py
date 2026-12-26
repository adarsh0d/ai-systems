"""Step 02 — Decompose the problem.

Every pipeline step is classified before any code is written: deterministic
code owns rules, arithmetic, authorization and side effects; an LLM is used
only where the input is unstructured language or judgement over text.
``Decomposition.validate`` rejects the two classic FDE mistakes — asking a
model to do arithmetic/policy, and writing brittle rules for free text.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TaskKind(Enum):
    DETERMINISTIC = "deterministic"
    LLM = "llm"
    HUMAN = "human"


# Work that must never be delegated to a model, however good the prompt is.
NEVER_LLM = {"arithmetic", "authorization", "payment", "policy_decision", "state_transition"}
# Work that deterministic rules handle badly and a model handles well.
NEEDS_LLM = {"free_text_extraction", "summarisation", "classification_of_text", "drafting"}


@dataclass(frozen=True)
class PipelineStep:
    name: str
    kind: TaskKind
    work: str  # one of the tags above, or a free-form label
    reason: str


@dataclass
class Decomposition:
    steps: list[PipelineStep]

    def validate(self) -> list[str]:
        problems: list[str] = []
        for step in self.steps:
            if step.kind is TaskKind.LLM and step.work in NEVER_LLM:
                problems.append(
                    f"{step.name}: {step.work} must be deterministic code, not an LLM"
                )
            if step.kind is TaskKind.DETERMINISTIC and step.work in NEEDS_LLM:
                problems.append(
                    f"{step.name}: {step.work} is unstructured; rules will be brittle, use an LLM"
                )
            if not step.reason.strip():
                problems.append(f"{step.name}: no reason recorded for {step.kind.value}")
        if not any(s.kind is TaskKind.HUMAN for s in self.steps):
            problems.append("no human step: where does judgement/escalation live?")
        return problems

    def by_kind(self, kind: TaskKind) -> list[PipelineStep]:
        return [s for s in self.steps if s.kind is kind]

    def summary(self) -> str:
        counts = {k.value: len(self.by_kind(k)) for k in TaskKind}
        return ", ".join(f"{v} {k}" for k, v in counts.items())
