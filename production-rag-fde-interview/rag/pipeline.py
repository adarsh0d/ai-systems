"""Query pipeline: auth principal -> semantic cache (validated) -> hybrid retrieve
wide -> rerank narrow -> route model -> grounded cited answer -> validate -> trace.
Generation is extractive offline; swap generate() for a real LLM call keeping
the same contract: answer only from context, cite every claim."""
from dataclasses import dataclass
from .ingestion import IngestionQueue, VectorIndex
from .retrieval import hybrid_search, rerank
from .cache import SemanticCache
from .routing import route, estimate_cost, count_tokens
from .observability import Trace, Metrics
from .models import tokens

@dataclass
class Answer:
    text: str; citations: list; cached: bool; model: str; trace: dict

def generate(query, context):
    """Offline extractive stand-in for the LLM call."""
    stop = {"how","do","does","what","is","the","a","an","of","to","for","many"}
    q = set(tokens(query)) - stop; best = []
    for chunk, _ in context:
        for sent in chunk.text.replace("\n", " ").split(". "):
            overlap = len(q & set(tokens(sent)))
            if overlap >= 2: best.append((overlap, sent.strip(), chunk))
    best.sort(key=lambda x: -x[0])
    if not best: return "I don't have grounded information to answer that.", []
    picked, cites = [], []
    for _, sent, chunk in best[:3]:
        picked.append(f"{sent} [{chunk.doc_id}]")
        if chunk.doc_id not in cites: cites.append(chunk.doc_id)
    return ". ".join(picked), cites

def validate_grounded(answer, citations, context):
    allowed = {c.doc_id for c, _ in context}
    return all(c in allowed for c in citations) and (bool(citations) or "don't have" in answer)

class RagPipeline:
    def __init__(self, cache_threshold=0.92):
        self.index = VectorIndex(); self.queue = IngestionQueue()
        self.cache = SemanticCache(threshold=cache_threshold); self.metrics = Metrics()
    def ingest(self, doc):
        accepted = self.queue.enqueue(doc)
        if accepted:
            self.queue.drain(self.index)
            self.cache.invalidate_tenant(doc.tenant_id)  # corpus changed
        return accepted
    def ask(self, principal, query):
        trace = Trace()
        with trace.span("cache.lookup"):
            hit = self.cache.get(principal, query, self.index.corpus_version)
        if hit:
            trace.set(cached=True, model="cache", citations=hit.citations)
            self.metrics.record(trace, 0.0, True)
            return Answer(hit.answer, hit.citations, True, "cache", trace.to_dict())
        with trace.span("retrieve.hybrid"):
            wide = hybrid_search(self.index, principal, query, wide_k=20)
        with trace.span("rerank"):
            context = rerank(query, wide, keep=5)
        decision = route(query, len(context))
        with trace.span("generate"):
            text, citations = generate(query, context)
        with trace.span("validate"):
            ok = validate_grounded(text, citations, context)
        if not ok: text, citations = "I don't have grounded information to answer that.", []
        in_tok = count_tokens(query) + sum(count_tokens(c.text) for c, _ in context)
        cost = estimate_cost(decision.model, in_tok, count_tokens(text))
        trace.set(cached=False, model=decision.model, route_reason=decision.reason,
                  retrieved=len(wide), context_chunks=len(context), citations=citations,
                  input_tokens=in_tok, cost_dollars=cost, grounded=ok,
                  tenant_id=principal.tenant_id)
        if ok and citations:
            self.cache.put(principal, query, text, citations, self.index.corpus_version)
        self.metrics.record(trace, cost, ok)
        return Answer(text, citations, False, decision.model, trace.to_dict())
