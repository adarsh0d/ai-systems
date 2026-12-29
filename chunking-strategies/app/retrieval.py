"""TF-IDF retrieval -- labelled stand-in for an embedding model + vector DB.

Deterministic, offline, no keys. Swap `TfidfIndex` for real embeddings and a
vector store in production; the chunking comparison and the eval harness do
not change.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from .chunking import Chunk, tokens

STOP = {"the", "a", "an", "is", "are", "do", "does", "i", "my", "me", "to",
        "of", "in", "on", "for", "and", "or", "what", "how", "when", "can",
        "must", "should", "until", "after", "before", "many", "much"}


def _terms(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOP]


class TfidfIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        df: Counter = Counter()
        self._tf: list[Counter] = []
        for chunk in chunks:
            tf = Counter(_terms(chunk.text))
            self._tf.append(tf)
            df.update(tf.keys())
        n = len(chunks)
        self._idf = {t: math.log((n + 1) / (c + 1)) + 1.0
                     for t, c in df.items()}
        self._vecs = [self._vectorise(tf) for tf in self._tf]
        self._norms = [math.sqrt(sum(v * v for v in vec.values())) or 1.0
                       for vec in self._vecs]

    def _vectorise(self, tf: Counter) -> dict[str, float]:
        return {t: (1 + math.log(c)) * self._idf.get(t, 1.0)
                for t, c in tf.items()}

    def search(self, query: str, k: int = 3) -> list[tuple[Chunk, float]]:
        q = self._vectorise(Counter(_terms(query)))
        qnorm = math.sqrt(sum(v * v for v in q.values())) or 1.0
        scored = []
        for chunk, vec, norm in zip(self.chunks, self._vecs, self._norms):
            dot = sum(q[t] * vec.get(t, 0.0) for t in q)
            scored.append((chunk, dot / (qnorm * norm)))
        # Deterministic: score desc, then chunk_id, so ties never flap.
        scored.sort(key=lambda item: (-item[1], item[0].chunk_id))
        return scored[:k]


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()
