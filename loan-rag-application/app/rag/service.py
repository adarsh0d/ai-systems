"""Offline loan-policy RAG: hybrid retrieval, citations, validated cache, evals.

No external model or credential is used. Embeddings are deterministic hashing
vectors (a labelled stand-in behind the same interface a real embedding model
would use); answers are extractive, so every sentence is traceable to a cited
chunk. Retrieved text is untrusted data, never instructions.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import POLICY_DIR

DIM = 256
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "is", "are", "should", "must"}
INJECTION = ("ignore previous", "ignore all", "system prompt", "disregard", "you are now")


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


def embed(text: str) -> list[float]:
    vec = [0.0] * DIM
    for tok in tokens(text):
        h = int(hashlib.sha256(tok.encode()).hexdigest(), 16)
        vec[h % DIM] += 1.0 if (h >> 8) % 2 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class RagDocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=100_000)
    allowed_roles: list[str] = Field(default_factory=lambda: ["reviewer", "administrator", "applicant"])


class RagQueryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=2000)
    top_k: int = Field(default=4, ge=1, le=10)


class Chunk(BaseModel):
    chunk_id: str
    document_id: str
    tenant_id: str
    title: str
    text: str
    version: str
    allowed_roles: list[str]


def chunk_text(text: str, size: int = 600, overlap: int = 80) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    for para in paras:
        if len(para) <= size:
            chunks.append(para)
        else:
            step = max(1, size - overlap)
            chunks.extend(para[i:i + size] for i in range(0, len(para), step))
    return chunks


class LoanRagService:
    def __init__(self, seed: bool = True):
        self.chunks: list[Chunk] = []
        self.vectors: dict[str, list[float]] = {}
        self.cache: dict[str, dict] = {}
        self.corpus_versions: dict[str, int] = {}
        if seed and POLICY_DIR.exists():
            for path in sorted(POLICY_DIR.glob("*.md")):
                self.ingest(
                    RagDocumentIn(document_id=path.stem, title=path.stem,
                                  text=path.read_text(encoding="utf-8")),
                    tenant_id="demo-bank",
                )

    def ingest(self, doc: RagDocumentIn, tenant_id: str) -> dict:
        checksum = hashlib.sha256(doc.text.encode()).hexdigest()
        version = checksum[:12]
        existing = [c for c in self.chunks
                    if c.tenant_id == tenant_id and c.document_id == doc.document_id]
        if existing and existing[0].version == version:
            return {"document_id": doc.document_id, "version": version,
                    "chunks": len(existing), "deduplicated": True}
        # Replace prior version; invalidate cache so stale answers never serve.
        self.chunks = [c for c in self.chunks
                       if not (c.tenant_id == tenant_id and c.document_id == doc.document_id)]
        pieces = chunk_text(doc.text)
        for i, piece in enumerate(pieces):
            chunk = Chunk(chunk_id=f"{doc.document_id}#{i}", document_id=doc.document_id,
                          tenant_id=tenant_id, title=doc.title, text=piece,
                          version=version, allowed_roles=doc.allowed_roles)
            self.chunks.append(chunk)
            self.vectors[chunk.chunk_id + "@" + tenant_id] = embed(piece)
        self.corpus_versions[tenant_id] = self.corpus_versions.get(tenant_id, 0) + 1
        self.cache = {k: v for k, v in self.cache.items() if v.get("tenant_id") != tenant_id}
        return {"document_id": doc.document_id, "version": version,
                "chunks": len(pieces), "deduplicated": False}

    def _search(self, question: str, tenant_id: str, role: str, top_k: int) -> list[dict]:
        # Authorization filter BEFORE ranking: other tenants/roles never enter scoring.
        visible = [c for c in self.chunks
                   if c.tenant_id == tenant_id and role in c.allowed_roles]
        q_tokens = tokens(question)
        q_vec = embed(question)
        df = Counter(t for c in visible for t in set(tokens(c.text)))
        n = max(1, len(visible))
        scored = []
        for chunk in visible:
            counts = Counter(tokens(chunk.text))
            bm25 = sum(
                (counts[t] * 2.2 / (counts[t] + 1.2)) * math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                for t in set(q_tokens) if counts[t]
            )
            vector = cosine(q_vec, self.vectors[chunk.chunk_id + "@" + tenant_id])
            score = bm25 + max(0.0, vector)
            if bm25 > 0 and score > 0:  # lexical overlap required; vector only re-ranks
                scored.append({"chunk": chunk, "score": round(score, 4),
                               "bm25": round(bm25, 4), "vector": round(vector, 4)})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]  # retrieve wide in production, rerank, send narrow

    def _ensure_seed(self, tenant_id: str) -> None:
        if any(c.tenant_id == tenant_id for c in self.chunks):
            return
        if POLICY_DIR.exists():
            for path in sorted(POLICY_DIR.glob("*.md")):
                self.ingest(RagDocumentIn(document_id=path.stem, title=path.stem,
                                          text=path.read_text(encoding="utf-8")),
                            tenant_id=tenant_id)

    def query(self, query: RagQueryIn, tenant_id: str, role: str) -> dict:
        self._ensure_seed(tenant_id)
        cache_key = hashlib.sha256(
            f"{tenant_id}|{role}|{self.corpus_versions.get(tenant_id, 0)}|{query.question.lower()}|{query.top_k}".encode()
        ).hexdigest()
        if cache_key in self.cache:
            return {**self.cache[cache_key], "cached": True}
        hits = self._search(query.question, tenant_id, role, query.top_k)
        citations, safe_texts, flagged = [], [], 0
        for hit in hits:
            chunk: Chunk = hit["chunk"]
            if any(p in chunk.text.lower() for p in INJECTION):
                flagged += 1
                continue  # untrusted retrieved instruction: excluded, never obeyed
            citations.append({"chunk_id": chunk.chunk_id, "document_id": chunk.document_id,
                              "version": chunk.version, "score": hit["score"]})
            safe_texts.append(chunk.text)
        if safe_texts:
            answer = " ".join(safe_texts[:2])
            grounded = True
        else:
            answer = "Insufficient policy evidence retrieved. Route to a human reviewer."
            grounded = False
        result = {"answer": answer, "citations": citations, "grounded": grounded,
                  "injection_chunks_excluded": flagged,
                  "corpus_version": self.corpus_versions.get(tenant_id, 0), "tenant_id": tenant_id, "cached": False,
                  "human_review_required": True}
        self.cache[cache_key] = result
        return result

    def evaluate(self) -> dict:
        golden = [
            ("debt to income review threshold", "demo-lending-policy"),
            ("income evidence pay statements", "demo-lending-policy"),
            ("human decision approve loan", "demo-lending-policy"),
        ]
        hits = 0
        for question, expected_doc in golden:
            result = self.query(RagQueryIn(question=question), "demo-bank", "reviewer")
            if any(c["document_id"] == expected_doc for c in result["citations"]):
                hits += 1
        recall = hits / len(golden)
        return {"golden_cases": len(golden), "recall_at_k": recall,
                "gate_passed": recall >= 0.8}
