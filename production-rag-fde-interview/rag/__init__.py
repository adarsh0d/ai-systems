"""Production RAG reference implementation (stdlib core, optional FastAPI app)."""
from .pipeline import RagPipeline, Answer
from .models import Document, Chunk, Principal
__all__ = ["RagPipeline", "Answer", "Document", "Chunk", "Principal"]
