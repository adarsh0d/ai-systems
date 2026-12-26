"""Step 05 — Engineer the AI layer.

Prompts are versioned artefacts, model output must fit a schema before any
code trusts it, retrieval is permission-scoped, model choice is a routing
decision with a cost, and context is budgeted. With no model configured a
clearly labelled offline extractor runs the same code path — never faked
as a model. Set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL for a real
OpenAI-compatible endpoint.
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from collections import Counter
from dataclasses import dataclass, field


# --- Versioned prompts --------------------------------------------------------

@dataclass
class PromptRegistry:
    _versions: dict[str, list[str]] = field(default_factory=dict)

    def register(self, name: str, template: str) -> int:
        versions = self._versions.setdefault(name, [])
        versions.append(template)
        return len(versions)  # version number, starting at 1

    def get(self, name: str, version: int | None = None) -> str:
        versions = self._versions[name]
        return versions[-1] if version is None else versions[version - 1]

    def render(self, name: str, version: int | None = None, **values) -> str:
        return self.get(name, version).format(**values)


# --- Structured output schema --------------------------------------------------

class SchemaError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    type: type
    required: bool = True


@dataclass(frozen=True)
class OutputSchema:
    """Minimal schema gate: types checked, unknown fields forbidden."""

    fields: dict[str, Field]

    def validate(self, payload: dict) -> dict:
        unknown = set(payload) - set(self.fields)
        if unknown:
            raise SchemaError(f"unknown fields: {sorted(unknown)}")
        for name, spec in self.fields.items():
            if name not in payload:
                if spec.required:
                    raise SchemaError(f"missing required field: {name}")
                continue
            value = payload[name]
            if spec.type is float and isinstance(value, int):
                payload = {**payload, name: float(value)}
                continue
            if not isinstance(value, spec.type) or isinstance(value, bool):
                raise SchemaError(f"field {name}: expected {spec.type.__name__}")
        return payload


# --- Permission-scoped retrieval (BM25 over in-memory docs) -------------------

@dataclass
class Document:
    doc_id: str
    tenant_id: str
    text: str


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class Retriever:
    """BM25 retrieval that can only ever return the caller's tenant docs."""

    def __init__(self, documents: list[Document]) -> None:
        self.documents = documents

    def search(self, tenant_id: str, query: str, top_k: int = 3) -> list[tuple[Document, float]]:
        pool = [d for d in self.documents if d.tenant_id == tenant_id]
        if not pool:
            return []
        doc_tokens = [_tokens(d.text) for d in pool]
        avg_len = sum(len(t) for t in doc_tokens) / len(pool)
        query_terms = _tokens(query)
        scored: list[tuple[Document, float]] = []
        for doc, tokens in zip(pool, doc_tokens):
            counts = Counter(tokens)
            score = 0.0
            for term in query_terms:
                df = sum(1 for t in doc_tokens if term in t)
                idf = math.log(1 + (len(pool) - df + 0.5) / (df + 0.5))
                tf = counts.get(term, 0)
                denom = tf + 1.5 * (0.25 + 0.75 * len(tokens) / max(avg_len, 1))
                score += idf * (tf * 2.5) / denom if tf else 0.0
            if score > 0:
                scored.append((doc, round(score, 4)))
        return sorted(scored, key=lambda pair: -pair[1])[:top_k]


# --- Model selection + context budget ------------------------------------------

@dataclass(frozen=True)
class ModelChoice:
    name: str
    cost_per_1k_tokens: float
    reason: str


def select_model(task: str, *, high_risk: bool = False) -> ModelChoice:
    if high_risk or task in {"adjudication", "legal"}:
        return ModelChoice("large", 0.01, "high-risk judgement: accuracy over cost")
    if task in {"extraction", "classification_of_text"}:
        return ModelChoice("small", 0.001, "structured extraction: small model + schema gate")
    return ModelChoice("medium", 0.004, "default drafting/summarisation")


def fit_context(parts: list[str], max_chars: int) -> str:
    """Join context parts inside a budget; later parts are dropped first."""
    kept: list[str] = []
    used = 0
    for part in parts:
        if used + len(part) > max_chars:
            break
        kept.append(part)
        used += len(part) + 1
    return "\n".join(kept)


# --- Extraction call ------------------------------------------------------------

@dataclass
class Extraction:
    fields: dict
    extractor: str  # model name, or "demo-offline-extractor"
    prompt_version: int


def extract_fields(text: str, schema: OutputSchema, prompts: PromptRegistry,
                   prompt_name: str = "extract") -> Extraction:
    """Call the configured model, or the labelled offline extractor.

    Either way the reply must pass the schema gate before it is returned.
    """
    version = len(prompts._versions.get(prompt_name, [1]))
    base_url, api_key, model = (os.getenv(k) for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"))
    if base_url and api_key and model:
        prompt = prompts.render(prompt_name, document=text)
        request = urllib.request.Request(
            base_url.rstrip("/") + "/chat/completions",
            data=json.dumps({
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
            }).encode(),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            reply = json.loads(response.read())["choices"][0]["message"]["content"]
        return Extraction(schema.validate(json.loads(reply)), model, version)
    return Extraction(schema.validate(_offline_extract(text)), "demo-offline-extractor", version)


def _offline_extract(text: str) -> dict:
    """Deterministic stand-in so the pipeline runs with no API key."""
    def find(pattern: str, cast=str, default=None):
        match = re.search(pattern, text, re.I)
        return cast(match.group(1).replace(",", "")) if match else default

    return {
        "claimant": find(
            r"claimant[:\s]+([A-Za-z. ]+?)(?=\s+(?:amount|incident)\b|$)",
            default="unknown",
        ).strip(),
        "amount": find(r"amount[:\s]+\$?([\d,]+(?:\.\d+)?)", float, 0.0),
        "incident": find(r"incident[:\s]+(.+)", default="").strip(),
        "confidence": 0.9,
    }
