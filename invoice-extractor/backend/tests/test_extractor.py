import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("OPENAI_API_KEY", None)

from fastapi.testclient import TestClient

from app.extractor import demo_extract
from app.main import app
from app.validation import validate_invoice

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
client = TestClient(app)


def test_health_demo_mode():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "mode": "demo"}


def test_clean_invoice_extracts_and_validates():
    text = (SAMPLES / "invoice-clean.txt").read_text()
    r = client.post("/extract", json={"text": text})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "demo"
    inv = body["invoice"]
    assert inv["vendor"] == "Northwind Studio Inc."
    assert inv["invoice_number"] == "INV-2026-0142"
    assert inv["due_date"] == "2026-12-31"
    assert len(inv["line_items"]) == 3
    assert inv["total"] == 3729.00
    assert body["warnings"] == []
    assert body["confidence"]["total"] > 0


def test_messy_invoice_produces_warnings():
    text = (SAMPLES / "invoice-messy.txt").read_text()
    inv, _ = demo_extract(text)
    warnings = validate_invoice(inv)
    joined = " ".join(warnings)
    assert "Missing field: due_date" in joined
    assert "Parts" in joined  # 3 x 80 != 200
    assert "Line items sum" in joined  # 830 != 900
    assert "Subtotal + tax" in joined  # 1017 != 1050


def test_schema_shape():
    r = client.post("/extract", json={"text": (SAMPLES / "invoice-clean.txt").read_text()})
    body = r.json()
    assert set(body) == {"mode", "invoice", "confidence", "warnings"}
    assert set(body["invoice"]) == {
        "vendor", "invoice_number", "issue_date", "due_date", "currency",
        "line_items", "subtotal", "tax", "total",
    }
    assert set(body["invoice"]["line_items"][0]) == {
        "description", "quantity", "unit_price", "amount",
    }


def test_empty_text_rejected():
    r = client.post("/extract", json={"text": "   "})
    assert r.status_code == 422
