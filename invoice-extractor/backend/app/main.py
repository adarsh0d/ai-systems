import io

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .extractor import extract
from .models import ExtractRequest, ExtractResponse
from .validation import validate_invoice

app = FastAPI(title="System 01 - Invoice Extractor")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    import os
    return {"status": "ok", "mode": "llm" if os.environ.get("OPENAI_API_KEY") else "demo"}


async def _run(text: str) -> ExtractResponse:
    if not text.strip():
        raise HTTPException(status_code=422, detail="Invoice text is empty")
    mode, invoice, confidence = await extract(text)
    return ExtractResponse(
        mode=mode,
        invoice=invoice,
        confidence=confidence,
        warnings=validate_invoice(invoice),
    )


@app.post("/extract", response_model=ExtractResponse)
async def extract_text(req: ExtractRequest):
    return await _run(req.text)


@app.post("/extract/file", response_model=ExtractResponse)
async def extract_file(file: UploadFile = File(...)):
    raw = await file.read()
    name = (file.filename or "").lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif name.endswith((".txt", ".md")):
        text = raw.decode("utf-8", errors="replace")
    else:
        raise HTTPException(status_code=415, detail="Upload a .txt or .pdf invoice")
    return await _run(text)
