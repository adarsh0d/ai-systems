"""Deterministic hashing embedder for offline tests.
Swap with a real embedding provider behind the same embed() interface."""
import hashlib, math
from .models import tokens
DIM = 128
def embed(text):
    v = [0.0]*DIM
    for t in tokens(text):
        h = int(hashlib.md5(t.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0 if (h >> 8) % 2 else -1.0
    n = math.sqrt(sum(x*x for x in v)) or 1.0
    return tuple(x/n for x in v)
def cosine(a, b): return sum(x*y for x, y in zip(a, b))
