"""Runtime configuration, read from environment variables only.

No credential value is ever stored in this repository. Optional model
providers are enabled purely by setting environment variables (locally via
your shell / a git-ignored .env, in Kubernetes via a Secret). With nothing
set, the app runs fully offline with extractive, cited answers.
"""
import os
from dataclasses import dataclass
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./loan_rag.db")
POLICY_DIR = Path(os.getenv("POLICY_DIR", "./data/policies"))
DEMO_TENANT_ID = os.getenv("DEMO_TENANT_ID", "demo-bank")
# Demo identity only. Production must use OIDC/JWT-verified claims.


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ReliabilitySettings:
    """Agent-step retry, workflow recovery, and circuit-breaker tuning."""

    # Per-agent-step attempts for transient failures (timeouts, 429, 5xx).
    agent_max_attempts: int = 3
    agent_retry_base_seconds: float = 0.2
    agent_retry_max_seconds: float = 5.0
    # Whole-workflow process() runs before the workflow is dead-lettered.
    workflow_max_attempts: int = 5
    # A "processing" workflow untouched for this long is considered stale
    # (crashed worker) and may be recovered.
    stale_processing_seconds: int = 300
    # Lease held by the worker running a checkpointed step.
    step_lease_seconds: int = 120
    # Circuit breaker around each model provider.
    breaker_failure_threshold: int = 3
    breaker_reset_seconds: float = 30.0
    # Local failure-injection drill. Never enable outside local testing.
    failure_injection_enabled: bool = False
    fail_once_steps: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "ReliabilitySettings":
        fail_once = tuple(
            step.strip()
            for step in os.getenv("FAIL_ONCE_STEPS", "").split(",")
            if step.strip()
        )
        return cls(
            agent_max_attempts=max(1, _int("AGENT_MAX_ATTEMPTS", 3)),
            agent_retry_base_seconds=max(0.0, _float("AGENT_RETRY_BASE_SECONDS", 0.2)),
            agent_retry_max_seconds=max(0.0, _float("AGENT_RETRY_MAX_SECONDS", 5.0)),
            workflow_max_attempts=max(1, _int("WORKFLOW_MAX_ATTEMPTS", 5)),
            stale_processing_seconds=max(1, _int("STALE_PROCESSING_SECONDS", 300)),
            step_lease_seconds=max(1, _int("STEP_LEASE_SECONDS", 120)),
            breaker_failure_threshold=max(1, _int("BREAKER_FAILURE_THRESHOLD", 3)),
            breaker_reset_seconds=max(0.0, _float("BREAKER_RESET_SECONDS", 30.0)),
            failure_injection_enabled=_bool("ALLOW_FAILURE_INJECTION", False),
            fail_once_steps=fail_once,
        )


@dataclass(frozen=True)
class ModelSettings:
    """Optional model generation with a secondary fallback provider.

    Fallback order: primary provider (any OpenAI-compatible endpoint) ->
    OpenRouter (secondary) -> offline extractive answer. Credentials are
    referenced by environment-variable *name* and read at call time; they
    are never stored on these objects, logged, or returned by the API.
    """

    primary_base_url: str = ""
    primary_model: str = ""
    primary_credential_env: str = "PRIMARY_MODEL_API_KEY"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = ""
    openrouter_credential_env: str = "OPENROUTER_API_KEY"
    openrouter_site_url: str = ""
    openrouter_app_name: str = "loan-rag-application"
    timeout_seconds: float = 30.0
    max_attempts_per_provider: int = 2
    retry_base_seconds: float = 0.5
    retry_max_seconds: float = 8.0
    max_output_tokens: int = 600

    @classmethod
    def from_env(cls) -> "ModelSettings":
        return cls(
            primary_base_url=os.getenv("PRIMARY_MODEL_BASE_URL", "").rstrip("/"),
            primary_model=os.getenv("PRIMARY_MODEL_NAME", ""),
            openrouter_base_url=os.getenv(
                "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
            ).rstrip("/"),
            openrouter_model=os.getenv("OPENROUTER_MODEL", ""),
            openrouter_site_url=os.getenv("OPENROUTER_SITE_URL", ""),
            openrouter_app_name=os.getenv("OPENROUTER_APP_NAME", "loan-rag-application"),
            timeout_seconds=max(1.0, _float("MODEL_TIMEOUT_SECONDS", 30.0)),
            max_attempts_per_provider=max(1, _int("MODEL_MAX_ATTEMPTS", 2)),
            retry_base_seconds=max(0.0, _float("MODEL_RETRY_BASE_SECONDS", 0.5)),
            retry_max_seconds=max(0.0, _float("MODEL_RETRY_MAX_SECONDS", 8.0)),
            max_output_tokens=max(1, _int("MODEL_MAX_OUTPUT_TOKENS", 600)),
        )

    def primary_configured(self) -> bool:
        return bool(
            self.primary_base_url
            and self.primary_model
            and os.getenv(self.primary_credential_env)
        )

    def openrouter_configured(self) -> bool:
        return bool(self.openrouter_model and os.getenv(self.openrouter_credential_env))

    def any_configured(self) -> bool:
        return self.primary_configured() or self.openrouter_configured()

    def fingerprint(self) -> str:
        """Non-secret identity of the generation config, for cache keys."""
        return (
            f"primary={self.primary_model if self.primary_configured() else 'off'};"
            f"openrouter={self.openrouter_model if self.openrouter_configured() else 'off'}"
        )


@dataclass(frozen=True)
class SecuritySettings:
    """Auth mode, rate limiting, and request limits.

    AUTH_MODE=demo   header identity (local development only)
    AUTH_MODE=jwt    HS256 JWT verified with a secret from the environment
                     (internal services); public deployments should front
                     this with OIDC/JWKS verification at the gateway.
    """

    auth_mode: str = "demo"
    jwt_credential_env: str = "AUTH_JWT_SECRET"
    jwt_issuer: str = ""
    jwt_audience: str = ""
    rate_limit_per_minute: int = 120
    max_body_bytes: int = 1_000_000

    @classmethod
    def from_env(cls) -> "SecuritySettings":
        return cls(
            auth_mode=os.getenv("AUTH_MODE", "demo").strip().lower(),
            jwt_issuer=os.getenv("AUTH_JWT_ISSUER", ""),
            jwt_audience=os.getenv("AUTH_JWT_AUDIENCE", ""),
            rate_limit_per_minute=max(1, _int("RATE_LIMIT_PER_MINUTE", 120)),
            max_body_bytes=max(1024, _int("MAX_BODY_BYTES", 1_000_000)),
        )
