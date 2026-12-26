"""Semantic cache: similarity is a signal, never permission to reuse.
Every hit re-validates tenant, role scope, corpus version and TTL."""
import time
from dataclasses import dataclass
from .embeddings import embed, cosine

@dataclass
class CacheEntry:
    query: str; embedding: tuple; answer: str; citations: list
    tenant_id: str; roles: frozenset; corpus_version: int; expires_at: float

class SemanticCache:
    def __init__(self, threshold=0.92, ttl_seconds=3600):
        self.entries, self.threshold, self.ttl = [], threshold, ttl_seconds
        self.hits = self.misses = self.false_hit_guard = 0
    def get(self, principal, query, corpus_version, now=None):
        now = now or time.time(); qv = embed(query)
        best, best_sim = None, -1
        for e in self.entries:
            sim = cosine(qv, e.embedding)
            if sim > best_sim: best, best_sim = e, sim
        if best is None or best_sim < self.threshold:
            self.misses += 1; return None
        valid = (best.tenant_id == principal.tenant_id
                 and bool(best.roles & principal.roles)
                 and best.corpus_version == corpus_version
                 and best.expires_at > now)
        if not valid:
            self.false_hit_guard += 1; self.misses += 1; return None
        self.hits += 1; return best
    def put(self, principal, query, answer, citations, corpus_version, now=None):
        now = now or time.time()
        self.entries.append(CacheEntry(query, embed(query), answer, citations,
            principal.tenant_id, principal.roles, corpus_version, now + self.ttl))
    def invalidate_tenant(self, tenant_id):
        self.entries = [e for e in self.entries if e.tenant_id != tenant_id]

def tune_threshold(pairs, thresholds=(0.7,0.8,0.85,0.9,0.92,0.95,0.98)):
    """pairs: (query_a, query_b, should_reuse). Pick threshold with zero false hits, max recall."""
    scored = [(cosine(embed(a), embed(b)), reuse) for a, b, reuse in pairs]
    best = None
    for t in thresholds:
        false_hits = sum(1 for s, r in scored if s >= t and not r)
        recall = sum(1 for s, r in scored if s >= t and r)
        if false_hits == 0 and (best is None or recall > best[1]): best = (t, recall)
    return best[0] if best else max(thresholds)
