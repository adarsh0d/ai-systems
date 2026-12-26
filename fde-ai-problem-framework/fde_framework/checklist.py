"""The 10-step FDE checklist, as data you can validate a design against.

Each step names the question it must answer and the evidence that proves it
was answered. A design is not ready to build until every step has evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Step:
    number: int
    title: str
    question: str
    evidence: tuple[str, ...]


STEPS: tuple[Step, ...] = (
    Step(
        1,
        "Understand the business outcome",
        "What exactly are we automating? What constitutes success?",
        ("named workflow owner", "baseline metric", "target metric"),
    ),
    Step(
        2,
        "Decompose the problem",
        "Which steps require an LLM, which require deterministic code?",
        ("step inventory", "llm vs deterministic split"),
    ),
    Step(
        3,
        "Establish boundaries",
        "Identity, tenant isolation, authorization, data privacy.",
        ("auth model", "tenant scoping rule", "pii handling rule"),
    ),
    Step(
        4,
        "Design the state machine",
        "What are the states, transitions, checkpoints and recovery paths?",
        ("state list", "transition table", "recovery path per failure"),
    ),
    Step(
        5,
        "Engineer the AI layer",
        "Prompts, structured outputs, retrieval, model selection, context management.",
        ("output schema", "model choice with reason", "context budget"),
    ),
    Step(
        6,
        "Control execution",
        "Validate outputs, authorize tools, handle side effects and human approvals.",
        ("output validation", "tool allow-list", "human approval gate"),
    ),
    Step(
        7,
        "Engineer failures",
        "Retries, idempotency, timeouts, fallbacks, compensation and reconciliation.",
        ("idempotency key", "timeout per dependency", "compensation path"),
    ),
    Step(
        8,
        "Measure quality",
        "Deterministic tests, LLM judge, golden datasets and business metrics.",
        ("golden dataset", "pass threshold", "business metric dashboard"),
    ),
    Step(
        9,
        "Make it observable",
        "Traces, logs, metrics, correlation IDs, cost and latency.",
        ("correlation id on every request", "cost per case", "latency budget"),
    ),
    Step(
        10,
        "Close the improvement loop",
        "Feedback, regression evaluation, versioning and controlled deployment.",
        ("feedback capture", "regression gate in ci", "rollback plan"),
    ),
)


@dataclass
class Checklist:
    """Evidence collected per step. Missing evidence blocks the build."""

    evidence: dict[int, set[str]] = field(default_factory=dict)

    def provide(self, step_number: int, item: str) -> None:
        step = self._step(step_number)
        if item not in step.evidence:
            raise ValueError(f"step {step_number} does not ask for {item!r}")
        self.evidence.setdefault(step_number, set()).add(item)

    def missing(self) -> dict[int, list[str]]:
        gaps: dict[int, list[str]] = {}
        for step in STEPS:
            have = self.evidence.get(step.number, set())
            missing = [item for item in step.evidence if item not in have]
            if missing:
                gaps[step.number] = missing
        return gaps

    def ready(self) -> bool:
        return not self.missing()

    def report(self) -> str:
        lines = []
        for step in STEPS:
            have = self.evidence.get(step.number, set())
            mark = "done" if len(have) == len(step.evidence) else "open"
            lines.append(f"{step.number:02d} [{mark}] {step.title}")
            for item in step.evidence:
                lines.append(f"     {'x' if item in have else ' '} {item}")
        return "\n".join(lines)

    @staticmethod
    def _step(number: int) -> Step:
        for step in STEPS:
            if step.number == number:
                return step
        raise ValueError(f"no step {number}")
