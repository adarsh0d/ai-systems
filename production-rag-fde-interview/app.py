"""FastAPI serving layer. Run: uvicorn app:app --port 8000
Auth is a demo header principal; replace with JWT verification at the gateway."""
from fastapi import FastAPI, Header
from pydantic import BaseModel
from rag import RagPipeline, Document, Principal
from rag.evals import run_evals, gate

app = FastAPI(title="Production RAG")
pipe = RagPipeline()

class IngestIn(BaseModel):
    doc_id: str; title: str; text: str; allowed_roles: list = ["employee"]; version: int = 1
class AskIn(BaseModel):
    query: str

def principal(tenant, user, roles):
    return Principal(tenant, user, frozenset(r.strip() for r in roles.split(",")))

@app.get("/health")
def health(): return {"ok": True, "chunks": len(pipe.index.chunks),
                      "corpus_version": pipe.index.corpus_version}
@app.post("/ingest")
def ingest(body: IngestIn, x_tenant: str = Header("acme")):
    doc = Document(body.doc_id, x_tenant, body.title, body.text,
                   frozenset(body.allowed_roles), body.version)
    return {"accepted": pipe.ingest(doc), "dead_letter": pipe.queue.dead_letter}
@app.post("/ask")
def ask(body: AskIn, x_tenant: str = Header("acme"), x_user: str = Header("u1"),
        x_roles: str = Header("employee")):
    a = pipe.ask(principal(x_tenant, x_user, x_roles), body.query)
    return {"answer": a.text, "citations": a.citations, "cached": a.cached,
            "model": a.model, "trace": a.trace}
@app.get("/metrics")
def metrics(): return pipe.metrics.summary()
