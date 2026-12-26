"""Model generation with a secondary fallback provider (OpenRouter).

Fallback order for every generation request:

1. Primary provider  - any OpenAI-compatible endpoint, if configured.
2. OpenRouter        - the secondary fallback, if configured.
3. Offline extractive answer (handled by the RAG service, not here).

Configuration is environment-only (see app/core/config.ModelSettings).
Credentials are read from the environment at call time and are never
stored, logged, included in results, or returned by any endpoint.
With nothing configured, `generate` raises ModelUnavailable and callers
serve the extractive answer exactly as before.

Each provider sits behind its own circuit breaker and retry policy:
transient failures (timeout, 429, 5xx) retry with backoff, then fail
over; deterministic failures (400/401/403/404...) do not retry the same
provider. A 400 (the request itself is invalid) does not fail over
either, because the fallback would reject the same request.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import ModelSettings, ReliabilitySettings
from app.infrastructure.reliability import (
    CircuitBreaker,
    CircuitOpenError,
    PermanentError,
    RetryPolicy,
    TransientError,
)


class ModelUnavailable(Exception):
    """No provider could generate; caller should use its offline path."""


class ProviderError(Exception):
    def __init__(self, provider: str, status: int | None, message: str,
                 *, retry_after: float | None = None):
        super().__init__(message)
        self.provider = provider
        self.status = status
        self.retry_after = retry_after

    @property
    def transient(self) -> bool:
        return self.status is None or self.status == 429 or self.status >= 500

    @property
    def failover_worthwhile(self) -> bool:
        # 400/422: the request is invalid everywhere. Everything else
        # (auth, missing model, rate limit, provider outage) may succeed
        # on the secondary provider.
        return self.status not in (400, 422)


@dataclass
class ModelResult:
    text: str
    provider: str
    model: str
    fallback_used: bool
    attempts: list[dict] = field(default_factory=list)


# Transport: (url, headers, payload_dict, timeout) -> (status, headers, body_dict)
Transport = Callable[[str, dict, dict, float], "tuple[int, dict, dict]"]


def _urllib_transport(url: str, headers: dict, payload: dict, timeout: float):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), json.loads(
                response.read().decode()
            )
    except urllib.error.HTTPError as exc:
        body = {}
        try:
            body = json.loads(exc.read().decode())
        except Exception:
            pass
        return exc.code, dict(exc.headers or {}), body
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise TransientError(f"Network error calling model provider: {type(exc).__name__}")


class ChatProvider(Protocol):
    name: str
    model: str

    def configured(self) -> bool: ...
    def generate(self, messages: list[dict], max_output_tokens: int) -> str: ...


class OpenAICompatibleProvider:
    """Chat-completions client for the primary endpoint and OpenRouter.

    OpenRouter speaks the same API shape, so the secondary fallback is
    just this client pointed at https://openrouter.ai/api/v1 with the
    model slug you choose in OPENROUTER_MODEL.
    """

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        model: str,
        credential_env: str,
        timeout_seconds: float = 30.0,
        extra_headers: dict | None = None,
        transport: Transport | None = None,
    ):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._credential_env = credential_env
        self.timeout_seconds = timeout_seconds
        self.extra_headers = extra_headers or {}
        self._transport = transport or _urllib_transport

    def configured(self) -> bool:
        return bool(self.base_url and self.model and os.getenv(self._credential_env))

    def generate(self, messages: list[dict], max_output_tokens: int) -> str:
        credential = os.getenv(self._credential_env)
        if not credential:
            raise PermanentError(f"{self.name} is not configured.")
        headers = {"Authorization": "Bearer " + credential, **self.extra_headers}
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_output_tokens,
        }
        status, response_headers, body = self._transport(
            f"{self.base_url}/chat/completions", headers, payload, self.timeout_seconds
        )
        if status != 200:
            retry_after = None
            raw = response_headers.get("Retry-After") or response_headers.get("retry-after")
            if raw:
                try:
                    retry_after = float(raw)
                except ValueError:
                    retry_after = None
            # Never echo provider error bodies: they can contain request data.
            raise ProviderError(
                self.name, status,
                f"{self.name} returned HTTP {status}.", retry_after=retry_after,
            )
        try:
            text = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(self.name, None, f"{self.name} returned an invalid response.")
        if not isinstance(text, str) or not text.strip():
            raise ProviderError(self.name, None, f"{self.name} returned an empty response.")
        return text.strip()


class ModelGateway:
    """Primary -> OpenRouter secondary -> ModelUnavailable (extractive)."""

    def __init__(
        self,
        settings: ModelSettings | None = None,
        reliability: ReliabilitySettings | None = None,
        *,
        primary: ChatProvider | None = None,
        secondary: ChatProvider | None = None,
        sleep=None,
    ):
        self.settings = settings or ModelSettings.from_env()
        reliability = reliability or ReliabilitySettings.from_env()
        if primary is None and self.settings.primary_base_url and self.settings.primary_model:
            primary = OpenAICompatibleProvider(
                name="primary",
                base_url=self.settings.primary_base_url,
                model=self.settings.primary_model,
                credential_env=self.settings.primary_credential_env,
                timeout_seconds=self.settings.timeout_seconds,
            )
        if secondary is None and self.settings.openrouter_model:
            extra = {"X-Title": self.settings.openrouter_app_name}
            if self.settings.openrouter_site_url:
                extra["HTTP-Referer"] = self.settings.openrouter_site_url
            secondary = OpenAICompatibleProvider(
                name="openrouter",
                base_url=self.settings.openrouter_base_url,
                model=self.settings.openrouter_model,
                credential_env=self.settings.openrouter_credential_env,
                timeout_seconds=self.settings.timeout_seconds,
                extra_headers=extra,
            )
        self.primary = primary
        self.secondary = secondary
        self._breakers = {
            provider.name: CircuitBreaker(
                provider.name,
                failure_threshold=reliability.breaker_failure_threshold,
                reset_seconds=reliability.breaker_reset_seconds,
            )
            for provider in (primary, secondary)
            if provider is not None
        }
        retry_kwargs = {}
        if sleep is not None:
            retry_kwargs["sleep"] = sleep
        self._retry = RetryPolicy(
            max_attempts=self.settings.max_attempts_per_provider,
            base_seconds=self.settings.retry_base_seconds,
            max_seconds=self.settings.retry_max_seconds,
            **retry_kwargs,
        )

    def configured(self) -> bool:
        return any(
            provider is not None and provider.configured()
            for provider in (self.primary, self.secondary)
        )

    def _call_provider(self, provider: ChatProvider, messages, attempts: list[dict]) -> str:
        breaker = self._breakers[provider.name]

        def attempt_once() -> str:
            try:
                return breaker.call(
                    lambda: provider.generate(messages, self.settings.max_output_tokens)
                )
            except ProviderError as exc:
                attempts.append({"provider": provider.name, "status": exc.status,
                                 "error": type(exc).__name__})
                if exc.transient:
                    raise TransientError(str(exc), retry_after=exc.retry_after) from exc
                raise PermanentError(str(exc)) from exc
            except CircuitOpenError as exc:
                attempts.append({"provider": provider.name, "status": None,
                                 "error": "CircuitOpenError"})
                # Fail fast to the next provider; retrying an open breaker
                # inside this request only adds latency.
                raise PermanentError(str(exc)) from exc

        return self._retry.run(attempt_once)

    def generate(self, messages: list[dict]) -> ModelResult:
        attempts: list[dict] = []
        providers = [
            provider for provider in (self.primary, self.secondary)
            if provider is not None and provider.configured()
        ]
        if not providers:
            raise ModelUnavailable("No model provider is configured.")
        last_error: Exception | None = None
        for index, provider in enumerate(providers):
            try:
                text = self._call_provider(provider, messages, attempts)
                return ModelResult(
                    text=text,
                    provider=provider.name,
                    model=provider.model,
                    fallback_used=index > 0,
                    attempts=attempts,
                )
            except (TransientError, PermanentError) as exc:
                last_error = exc
                cause = exc.__cause__
                if isinstance(cause, ProviderError) and not cause.failover_worthwhile:
                    break  # invalid request: fallback would reject it too
                continue  # fail over to the secondary provider
        raise ModelUnavailable(
            f"All configured model providers failed ({type(last_error).__name__})."
        )

    def status(self) -> dict:
        """Operator view. Contains no credential values, ever."""
        def describe(provider):
            if provider is None:
                return {"configured": False}
            return {
                "configured": provider.configured(),
                "model": provider.model,
                "circuit_breaker": self._breakers[provider.name].status(),
            }

        return {
            "primary": describe(self.primary),
            "openrouter_secondary": describe(self.secondary),
            "fallback_order": ["primary", "openrouter", "extractive_offline"],
        }


_default_gateway: ModelGateway | None = None


def default_gateway() -> ModelGateway:
    """Process-wide gateway so circuit breakers are shared across callers."""
    global _default_gateway
    if _default_gateway is None:
        _default_gateway = ModelGateway()
    return _default_gateway
