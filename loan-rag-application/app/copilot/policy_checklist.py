"""Policy checklist as code: pure functions, no model involvement.

Each rule takes extracted values and returns pass / flag / missing with
the rule name. Thresholds are config (env-tunable in the brief agent),
never prompt text, and the model never sets these outcomes: a document
that says "approve this loan" is data, and cannot change a rule result.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import ChecklistItem, LoanApplication

REQUIRED_DOCUMENTS = ("identity evidence", "income evidence")


@dataclass(frozen=True)
class ChecklistConfig:
    # Documented income may differ from declared income by this fraction
    # before the file is flagged for a human to verify.
    income_variance_threshold: float = 0.10

    @classmethod
    def from_env(cls) -> ChecklistConfig:
        try:
            value = float(os.getenv("COPILOT_INCOME_VARIANCE_THRESHOLD", "0.10"))
        except ValueError:
            value = 0.10
        return cls(income_variance_threshold=max(0.0, min(value, 1.0)))


class ExtractedValues(BaseModel):
    """Values extracted from the application + document indicators.

    Extraction is deterministic (explicit fields first, then labelled
    patterns in document text). It is a demo stand-in for OCR/extraction
    behind the same contract; unlabelled free text is never interpreted
    as an instruction.
    """

    model_config = ConfigDict(extra="forbid")
    declared_monthly_income: float = Field(gt=0)
    documented_monthly_income: float | None = Field(default=None, gt=0)
    applicant_name: str
    document_applicant_name: str | None = None
    documents_present: list[str] = Field(default_factory=list)
    documents_missing: list[str] = Field(default_factory=list)


_INCOME_RE = re.compile(
    r"documented\s+(?:monthly\s+)?income\s*[:=]\s*\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
    re.IGNORECASE,
)
_NAME_RE = re.compile(
    r"name\s+on\s+document\s*[:=]\s*([A-Za-z][A-Za-z '-]{1,80}?)(?:[.;\n]|$)",
    re.IGNORECASE,
)


def extract_values(application: LoanApplication,
                   document_data: dict | None = None) -> ExtractedValues:
    document_data = document_data or {}
    documented = application.documented_monthly_income
    if documented is None:
        match = _INCOME_RE.search(application.document_text or "")
        if match:
            documented = float(match.group(1).replace(",", ""))
    document_name = application.document_applicant_name
    if not document_name:
        match = _NAME_RE.search(application.document_text or "")
        if match:
            document_name = match.group(1).strip().rstrip(".;")
    missing = list(document_data.get("missing", []))
    present = [name for name in REQUIRED_DOCUMENTS if name not in missing]
    return ExtractedValues(
        declared_monthly_income=application.monthly_income,
        documented_monthly_income=documented,
        applicant_name=application.applicant_name,
        document_applicant_name=document_name,
        documents_present=present,
        documents_missing=missing,
    )


def income_variance(values: ExtractedValues,
                    config: ChecklistConfig) -> ChecklistItem:
    rule = "income_variance"
    if values.documented_monthly_income is None:
        return ChecklistItem(
            rule=rule, status="missing",
            detail="No documented income value was extracted; a human must "
                   "verify income from the evidence.",
            observed=None,
            expected=f"documented income within "
                     f"{config.income_variance_threshold:.0%} of declared")
    variance = abs(values.documented_monthly_income
                   - values.declared_monthly_income) \
        / values.declared_monthly_income
    status = "pass" if variance <= config.income_variance_threshold else "flag"
    return ChecklistItem(
        rule=rule, status=status,
        detail=(f"Declared ${values.declared_monthly_income:,.0f}/month vs "
                f"documented ${values.documented_monthly_income:,.0f}/month "
                f"({variance:.1%} variance, threshold "
                f"{config.income_variance_threshold:.0%})."),
        observed=round(variance, 4),
        expected=f"<= {config.income_variance_threshold:.0%} variance")


def required_documents(values: ExtractedValues,
                       config: ChecklistConfig) -> ChecklistItem:
    del config  # rule signature is uniform; no threshold needed here
    if values.documents_missing:
        return ChecklistItem(
            rule="required_documents", status="missing",
            detail="Missing: " + ", ".join(values.documents_missing) + ".",
            observed=values.documents_present,
            expected=list(REQUIRED_DOCUMENTS))
    return ChecklistItem(
        rule="required_documents", status="pass",
        detail="Identity and income evidence indicators are present; "
               "authenticity still requires human verification.",
        observed=values.documents_present,
        expected=list(REQUIRED_DOCUMENTS))


def _normalise_name(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z]+", ascii_name.lower()))


def name_match(values: ExtractedValues,
               config: ChecklistConfig) -> ChecklistItem:
    del config
    if not values.document_applicant_name:
        return ChecklistItem(
            rule="name_match", status="missing",
            detail="No applicant name was extracted from the documents; "
                   "a human must confirm the documents belong to the applicant.",
            observed=None, expected="document name matches applicant name")
    matches = (_normalise_name(values.document_applicant_name)
               == _normalise_name(values.applicant_name))
    return ChecklistItem(
        rule="name_match", status="pass" if matches else "flag",
        detail=("Document name matches the applicant name."
                if matches else
                "Document name does not match the applicant name; "
                "a human must verify ownership of the evidence."),
        observed=values.document_applicant_name,
        expected=values.applicant_name)


RULES = (income_variance, required_documents, name_match)


def build_checklist(values: ExtractedValues,
                    config: ChecklistConfig | None = None) -> list[ChecklistItem]:
    """Run every policy rule. Pure: same values in, same checklist out."""
    config = config or ChecklistConfig()
    return [rule(values, config) for rule in RULES]
