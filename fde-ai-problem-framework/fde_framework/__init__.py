"""FDE AI problem framework: all 10 steps as runnable code.

01 outcome · 02 decompose · 03 boundaries · 04 state_machine · 05 ai_layer
06 control · 07 failures · 08 evals · 09 observability · 10 improvement
Plus ``pipeline.ClaimPipeline``: the steps wired into one reference system.
"""

from .ai_layer import (
    Document, Extraction, Field, OutputSchema, PromptRegistry, Retriever,
    SchemaError, extract_fields, fit_context, select_model,
)
from .boundaries import (
    BoundaryError, Forbidden, NotFound, Principal, Role, TenantStore,
    Unauthenticated, issue_token, redact_pii, verify_token,
)
from .checklist import STEPS, Checklist, Step
from .control import Approval, Tool, ToolGateway, payload_hash
from .decompose import Decomposition, PipelineStep, TaskKind
from .evals import EvalCase, EvalReport, run_evals
from .failures import (
    CircuitBreaker, CircuitOpen, CompensationStack, DependencyTimeout,
    IdempotencyLedger, reconcile, retry, with_timeout,
)
from .improvement import Canary, Feedback, FeedbackStore, VersionRegistry
from .observability import Span, Tracer
from .outcome import BusinessOutcome, Metric
from .pipeline import ClaimPipeline, check_claim, decomposition, outcome
from .state_machine import InvalidTransition, State, Workflow

__all__ = [
    "STEPS", "Approval", "BoundaryError", "BusinessOutcome", "Canary",
    "Checklist", "CircuitBreaker", "CircuitOpen", "ClaimPipeline",
    "CompensationStack", "Decomposition", "DependencyTimeout", "Document",
    "EvalCase", "EvalReport", "Extraction", "Feedback", "FeedbackStore",
    "Field", "Forbidden", "IdempotencyLedger", "InvalidTransition", "Metric",
    "NotFound", "OutputSchema", "PipelineStep", "Principal", "PromptRegistry",
    "Retriever", "Role", "SchemaError", "Span", "State", "Step", "TaskKind",
    "TenantStore", "Tool", "ToolGateway", "Tracer", "Unauthenticated",
    "VersionRegistry", "Workflow", "check_claim", "decomposition",
    "extract_fields", "fit_context", "issue_token", "outcome", "payload_hash",
    "reconcile", "redact_pii", "retry", "run_evals", "select_model",
    "verify_token", "with_timeout",
]
