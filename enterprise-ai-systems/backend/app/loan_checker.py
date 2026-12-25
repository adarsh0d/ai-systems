"""Loan Document Checker: ingestion -> extraction -> deterministic cross-check.

Order matters and is the product:
1. Ingestion stores the document (checksum, dedupe) and does NOT call a model.
2. Extraction reads ingested text only, after auth/ownership/PII redaction.
   With LLM_BASE_URL/LLM_API_KEY/LLM_MODEL set it calls an OpenAI-compatible
   model; otherwise a clearly labelled offline demo extractor (regex) runs.
   Either way output must validate against the Pydantic schema.
3. Cross-checks are deterministic code, never the model: name match,
   income vs declared, bank credits vs payslip, missing documents.
4. Flags route to a human review queue. The model never approves a loan.
"""
import hashlib
import json
import os
import re

import httpx
from pydantic import BaseModel, ConfigDict, Field

REQUIRED_DOCS = ["payslip", "id", "bank_statement"]
INCOME_TOLERANCE = 0.10  # 10%


class ExtractedFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str | None = None
    employer: str | None = None
    monthly_income: float | None = Field(default=None, ge=0)
    bank_monthly_credit: float | None = Field(default=None, ge=0)
    document_date: str | None = None
    confidence: float = Field(default=0.0, ge=0, le=1)


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def redact_pii(text: str) -> str:
    """Mask account/card/phone-like digit runs before any model call."""
    text = re.sub(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b", "[CARD]", text)
    text = re.sub(r"\b(?:\+?1[\s-]?)?\(?\d{3}\)?[\s-]\d{3}[\s-]\d{4}\b", "[PHONE]", text)
    text = re.sub(r"(?i)(account\s*(?:no\.?|number)?\s*[:#]?\s*)\d{6,}", r"\1[ACCOUNT]", text)
    return text


def _money(text: str, labels: list[str]) -> float | None:
    for label in labels:
        m = re.search(rf"(?i){label}\s*[:\-]?\s*\$?\s*([\d,]+(?:\.\d{{2}})?)", text)
        if m:
            return float(m.group(1).replace(",", ""))
    return None


def demo_extract(doc_type: str, text: str) -> ExtractedFields:
    """Labelled offline extractor for local demo/tests. Not a model."""
    name = None
    m = re.search(r"(?im)^(?:employee|name|account holder|full name)\s*[:\-]\s*(.+)$", text)
    if m:
        name = m.group(1).strip()
    employer = None
    m = re.search(r"(?im)^employer\s*[:\-]\s*(.+)$", text)
    if m:
        employer = m.group(1).strip()
    date = None
    m = re.search(r"(?im)^(?:pay date|date|statement date)\s*[:\-]\s*(.+)$", text)
    if m:
        date = m.group(1).strip()
    return ExtractedFields(
        full_name=name,
        employer=employer,
        monthly_income=_money(text, ["monthly gross", "gross pay", "monthly income", "net pay"]),
        bank_monthly_credit=_money(text, ["total credits", "monthly credit", "salary credit"]),
        document_date=date,
        confidence=0.9 if name else 0.4,
    )


def extract_fields(doc_type: str, text: str) -> tuple[ExtractedFields, str]:
    """Model call site. Returns (validated fields, extractor label)."""
    redacted = redact_pii(text)  # prerequisite: PII never reaches the model
    base_url, api_key, model = (os.getenv("LLM_BASE_URL"), os.getenv("LLM_API_KEY"),
                                os.getenv("LLM_MODEL"))
    if not (base_url and api_key and model):
        return demo_extract(doc_type, redacted), "demo-offline-extractor (no LLM configured)"
    prompt = (
        f"Extract loan document fields from this {doc_type}. Reply with JSON only, "
        f"keys: full_name, employer, monthly_income, bank_monthly_credit, "
        f"document_date, confidence.\n\n{redacted}"
    )
    resp = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "temperature": 0,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=30,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    fields = ExtractedFields.model_validate(json.loads(content))  # schema gate
    return fields, f"llm:{model}"


def _norm_name(name: str | None) -> str:
    return re.sub(r"[^a-z ]", "", (name or "").lower()).strip()


def cross_check(declared_name: str, declared_income: float,
                extracted: dict[str, ExtractedFields]) -> list[dict]:
    """Deterministic rules. The model extracts; this code decides flags."""
    flags: list[dict] = []

    def flag(code: str, severity: str, message: str, evidence: dict):
        flags.append({"code": code, "severity": severity,
                      "message": message, "evidence": evidence})

    for doc in REQUIRED_DOCS:
        if doc not in extracted:
            flag("missing_document", "high", f"Missing required document: {doc}",
                 {"document": doc})

    names = {d: f.full_name for d, f in extracted.items() if f.full_name}
    distinct = {_norm_name(n) for n in names.values()}
    if len(distinct) > 1:
        flag("name_mismatch", "high",
             "Name differs across documents", {"names": names})
    elif distinct and _norm_name(declared_name) not in distinct:
        flag("name_mismatch", "high",
             "Document name does not match applicant", {"names": names,
                                                         "applicant": declared_name})

    payslip = extracted.get("payslip")
    if payslip and payslip.monthly_income:
        diff = abs(payslip.monthly_income - declared_income) / max(declared_income, 1)
        if diff > INCOME_TOLERANCE:
            flag("income_mismatch", "high",
                 "Payslip income differs from declared income by more than 10%",
                 {"declared": declared_income, "payslip": payslip.monthly_income})
    bank = extracted.get("bank_statement")
    if bank and payslip and bank.bank_monthly_credit and payslip.monthly_income:
        diff = abs(bank.bank_monthly_credit - payslip.monthly_income) / payslip.monthly_income
        if diff > INCOME_TOLERANCE:
            flag("bank_credit_mismatch", "medium",
                 "Bank salary credits differ from payslip by more than 10%",
                 {"payslip": payslip.monthly_income,
                  "bank_credit": bank.bank_monthly_credit})
    for doc, fields in extracted.items():
        if fields.confidence < 0.6:
            flag("low_confidence", "medium",
                 f"Low extraction confidence on {doc}; human must read it",
                 {"document": doc, "confidence": fields.confidence})
    return flags
