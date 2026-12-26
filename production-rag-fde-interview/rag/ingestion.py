"""Async-style ingestion: queue -> extract -> chunk -> embed -> versioned index.
Idempotency keys make redelivery safe; failures retry then dead-letter."""
from collections import deque
from .models import Chunk, sha
from .embeddings import embed

def chunk_text(text, size=60, overlap=10):
    words = text.split()
    if not words: return []
    out, i = [], 0
    while i < len(words):
        out.append(" ".join(words[i:i+size]))
        if i + size >= len(words): break
        i += max(1, size - overlap)
    return out

class IngestionQueue:
    def __init__(self, max_retries=3):
        self.queue, self.dead_letter, self.seen = deque(), [], set()
        self.max_retries = max_retries
    def enqueue(self, doc):
        key = f"{doc.tenant_id}:{doc.doc_id}:v{doc.version}:{doc.checksum}"
        if key in self.seen: return False          # idempotent redelivery
        self.seen.add(key); self.queue.append((doc, 0)); return True
    def drain(self, index):
        processed = 0
        while self.queue:
            doc, attempt = self.queue.popleft()
            try:
                if not doc.text.strip(): raise ValueError("empty document")
                corpus = f"{doc.tenant_id}-corpus-v{index.corpus_version}"
                chunks = [Chunk(f"{doc.doc_id}#{i}", doc.doc_id, doc.tenant_id, doc.title,
                                t, doc.allowed_roles, doc.version, corpus, embed(t))
                          for i, t in enumerate(chunk_text(doc.text))]
                index.replace_document(doc, chunks); processed += 1
            except Exception as e:
                if attempt + 1 >= self.max_retries:
                    self.dead_letter.append({"doc_id": doc.doc_id, "error": str(e)})
                else:
                    self.queue.append((doc, attempt + 1))  # backoff in real worker
        return processed

class VectorIndex:
    """In-memory stand-in for Qdrant/Pinecone with tenant+role payload filters."""
    def __init__(self): self.chunks = {}; self.corpus_version = 1
    def replace_document(self, doc, chunks):
        self.chunks = {k: v for k, v in self.chunks.items()
                       if not (v.doc_id == doc.doc_id and v.tenant_id == doc.tenant_id)}
        for c in chunks: self.chunks[c.chunk_id] = c
        self.corpus_version += 1
    def visible_chunks(self, principal):
        return [c for c in self.chunks.values() if c.visible_to(principal)]
    def rollback_to(self, snapshot): self.chunks = dict(snapshot)
    def snapshot(self): return dict(self.chunks)
