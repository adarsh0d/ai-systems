"""Hybrid retrieval (BM25 + vector, RRF fusion) then rerank: retrieve wide, send narrow."""
import math
from collections import Counter
from .models import tokens
from .embeddings import embed, cosine

def bm25_scores(query, chunks):
    q = tokens(query); docs = [tokens(c.text) for c in chunks]
    avg = sum(len(d) for d in docs)/max(1, len(docs)); scores = []
    df = Counter(t for d in docs for t in set(d)); n = len(docs)
    for d in docs:
        tf = Counter(d); s = 0.0
        for t in q:
            if t not in tf: continue
            idf = math.log(1 + (n - df[t] + 0.5)/(df[t] + 0.5))
            s += idf * tf[t]*2.2/(tf[t] + 1.2*(0.25 + 0.75*len(d)/max(avg, 1)))
        scores.append(s)
    return scores

def hybrid_search(index, principal, query, wide_k=20):
    chunks = index.visible_chunks(principal)   # permission filter BEFORE ranking
    if not chunks: return []
    bm = bm25_scores(query, chunks); qv = embed(query)
    vec = [cosine(qv, c.embedding) for c in chunks]
    def ranks(scores):
        order = sorted(range(len(scores)), key=lambda i: -scores[i])
        return {i: r for r, i in enumerate(order)}
    rb, rv = ranks(bm), ranks(vec)
    fused = sorted(range(len(chunks)),
                   key=lambda i: -(1/(60+rb[i]) + 1/(60+rv[i])))
    return [(chunks[i], 1/(60+rb[i]) + 1/(60+rv[i])) for i in fused[:wide_k]]

def rerank(query, hits, keep=5):
    q = set(tokens(query)); seen, out = set(), []
    scored = sorted(hits, key=lambda h: -(len(q & set(tokens(h[0].text)))/max(1, len(q)) + h[1]))
    for chunk, score in scored:
        key = chunk.text[:80]
        if key in seen: continue               # dedupe context, save tokens
        seen.add(key); out.append((chunk, score))
        if len(out) >= keep: break
    return out
