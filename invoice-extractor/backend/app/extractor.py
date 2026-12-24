"""Extraction layer.

Two modes, same contract:
- llm:  OPENAI_API_KEY set -> call an OpenAI-compatible model with a JSON
        schema (structured outputs), then validate with Pydantic.
- demo: no key -> deterministic rule-based parser for the sample format,
        so the demo always runs offline and free.
Either way the result passes through the same arithmetic validation.
"""
import json
import os
import re

import httpx

from .models import Invoice, LineItem

MONEY = r"[-+]?\$?\s*([\d,]+\.\d{2})"


def _money(text: str, label: str) -> float | None:
    m = re.search(rf"^\s*{label}\s*:?\s*{MONEY}", text, re.IGNORECASE | re.MULTILINE)
    return float(m.group(1).replace(",", "")) if m else None


def _field(text: str, label: str) -> str | None:
    m = re.search(rf"{label}\s*:\s*(.+)", text, re.IGNORECASE)
    return m.group(1).strip() if m else None


def demo_extract(text: str) -> tuple[Invoice, dict[str, float]]:
    inv = Invoice(
        vendor=_field(text, r"Vendor"),
        invoice_number=_field(text, r"Invoice\s*(?:#|No\.?|Number)"),
        issue_date=_field(text, r"Issue\s*date"),
        due_date=_field(text, r"Due\s*date"),
        currency=_field(text, r"Currency"),
        subtotal=_money(text, r"Subtotal"),
        tax=_money(text, r"Tax"),
        total=_money(text, r"Total"),
    )

    # Line items: "Description | qty | unit_price | amount"
    #          or "Description x2 @ 50.00 = 100.00"
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"(.+?)\s*\|\s*([\d.]+)\s*\|\s*\$?([\d,]+\.\d{2})\s*\|\s*\$?([\d,]+\.\d{2})", line)
        if m:
            inv.line_items.append(LineItem(
                description=m.group(1).strip(),
                quantity=float(m.group(2)),
                unit_price=float(m.group(3).replace(",", "")),
                amount=float(m.group(4).replace(",", "")),
            ))
            continue
        m = re.match(r"(.+?)\s+x\s*([\d.]+)\s*@\s*\$?([\d,]+\.\d{2})\s*=\s*\$?([\d,]+\.\d{2})", line, re.IGNORECASE)
        if m:
            inv.line_items.append(LineItem(
                description=m.group(1).strip(),
                quantity=float(m.group(2)),
                unit_price=float(m.group(3).replace(",", "")),
                amount=float(m.group(4).replace(",", "")),
            ))

    confidence = {
        field: (0.95 if getattr(inv, field) not in (None, "", []) else 0.0)
        for field in ("vendor", "invoice_number", "issue_date", "due_date",
                      "currency", "line_items", "subtotal", "tax", "total")
    }
    return inv, confidence


async def llm_extract(text: str) -> tuple[Invoice, dict[str, float]]:
    api_key = os.environ["OPENAI_API_KEY"]
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    schema = Invoice.model_json_schema()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Extract invoice fields exactly as written. Use null for anything "
                "not present. Dates as YYYY-MM-DD. Numbers without currency symbols."
            )},
            {"role": "user", "content": text},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "invoice", "strict": False, "schema": schema},
        },
        "temperature": 0,
    }
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    inv = Invoice.model_validate(json.loads(content))  # Pydantic is the contract
    confidence = {
        field: (0.9 if getattr(inv, field) not in (None, "", []) else 0.0)
        for field in ("vendor", "invoice_number", "issue_date", "due_date",
                      "currency", "line_items", "subtotal", "tax", "total")
    }
    return inv, confidence


async def extract(text: str) -> tuple[str, Invoice, dict[str, float]]:
    if os.environ.get("OPENAI_API_KEY"):
        inv, conf = await llm_extract(text)
        return "llm", inv, conf
    inv, conf = demo_extract(text)
    return "demo", inv, conf
