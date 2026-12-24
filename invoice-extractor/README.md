# System 01 — Invoice Extractor (Structured Outputs)

Part 1 of the **30 AI Systems** series for existing developers.
Stack, as always: **Next.js + Python**.

Paste an invoice, get back validated structured JSON — vendor, dates,
line items, totals — plus warnings when the numbers don't add up.

## Architecture

```
┌─────────────────────────────┐        HTTP / JSON        ┌──────────────────────────────┐
│  Next.js (frontend/)        │  ───────────────────────▶ │  FastAPI (backend/)          │
│  product surface            │   POST /extract {text}    │  AI service                  │
│  paste / load sample        │                           │                              │
│  fields + line items table  │  ◀─────────────────────── │  extract()                   │
│  warnings, raw JSON, badge  │   {mode, invoice,         │   ├─ LLM mode: structured    │
└─────────────────────────────┘    confidence, warnings}  │   │  outputs (JSON schema)   │
                                                           │   └─ demo mode: rule-based   │
                                                           │  Pydantic validation         │
                                                           │  arithmetic checks           │
                                                           └──────────────────────────────┘
```

The pattern to teach: **the model proposes, the schema constrains,
validation decides.** Structured outputs give you shape; your own
checks give you trust.

## Run it

Backend (terminal 1):

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```

Frontend (terminal 2):

```bash
cd frontend
npm install
npm run dev        # http://localhost:3000
```

Open http://localhost:3000, click **Load clean sample → Extract**,
then **Load messy sample → Extract** to see the failure case.

## Demo mode vs LLM mode

No API key? It still works. With no key the backend runs a
deterministic rule-based extractor over the sample format and labels
the response `"mode": "demo"` (amber badge in the UI). Nothing is
charged, nothing leaves your machine.

To use a real model, set environment variables before starting the
backend:

```bash
export OPENAI_API_KEY=sk-...                 # required for LLM mode
export OPENAI_BASE_URL=https://api.openai.com/v1   # optional, any OpenAI-compatible endpoint
export OPENAI_MODEL=gpt-4o-mini              # optional
```

LLM mode sends the invoice with a JSON schema generated from the
Pydantic model (`response_format: json_schema`), validates the reply
with Pydantic, then runs the **same** arithmetic checks. The response
is labelled `"mode": "llm"`.

## API

| Endpoint | What it does |
|---|---|
| `GET /health` | `{status, mode}` |
| `POST /extract` | `{text}` → structured invoice + confidence + warnings |
| `POST /extract/file` | multipart `.txt` or `.pdf` upload → same response |

Response shape:

```json
{
  "mode": "demo",
  "invoice": {
    "vendor": "Northwind Studio Inc.",
    "invoice_number": "INV-2026-0142",
    "issue_date": "2026-12-01",
    "due_date": "2026-12-31",
    "currency": "CAD",
    "line_items": [{"description": "Website redesign", "quantity": 1, "unit_price": 2400.0, "amount": 2400.0}],
    "subtotal": 3300.0, "tax": 429.0, "total": 3729.0
  },
  "confidence": {"vendor": 0.95, "...": 0.95},
  "warnings": []
}
```

Validation warnings catch: missing fields, line item
`quantity × unit_price ≠ amount`, line items not summing to the
subtotal, and `subtotal + tax ≠ total`. Try `samples/invoice-messy.txt`
— it triggers all four.

## Tests

```bash
cd backend && .venv/bin/python -m pytest tests -q
```

## The 60-second video

- **0–5s Hook:** finished UI on screen. "I built a system that reads
  invoices and returns clean, validated JSON. No regex soup, no
  praying the model behaves."
- **5–15s Architecture:** diagram above. "Next.js is the product
  surface. Python FastAPI is the AI brain. They talk over HTTP, and
  the contract is a Pydantic schema."
- **15–40s Build, three steps:** (1) Define the invoice as a Pydantic
  model — that's your contract. (2) Send that schema to the model as
  structured outputs, so it can only reply in your shape. (3) Validate
  anyway: line items must sum to the subtotal, subtotal plus tax must
  equal the total.
- **40–52s Demo + failure:** clean invoice extracts perfectly. Then
  the messy one: missing due date, parts line doesn't multiply out,
  totals don't add up — and the system flags all four instead of
  silently storing bad data.
- **52–60s Lesson + CTA:** "Structured outputs give you shape.
  Validation gives you trust. Full code is linked. Tomorrow, System 2:
  a streaming chat assistant with memory."

## Limitations (be honest on camera)

- Demo mode only parses the sample format; real invoices need LLM mode.
- Confidence scores are presence-based placeholders, not calibrated.
- PDF support is text extraction only — scanned invoices need OCR/vision.
