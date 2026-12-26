from app.domain.models import LoanApplication, AgentFinding


class DocumentAgent:
    """Demo document checks. Real PDF extraction/OCR is intentionally an adapter point."""

    def run(self, application: LoanApplication) -> AgentFinding:
        names = " ".join(application.documents).lower()
        text = application.document_text.lower()
        has_identity = any(x in names or x in text for x in ("identity", "passport", "driver license"))
        has_income = any(x in names or x in text for x in ("income", "paystub", "salary", "bank statement"))
        missing = []
        if not has_identity:
            missing.append("identity evidence")
        if not has_income:
            missing.append("income evidence")
        status = "complete" if not missing else "needs_information"
        return AgentFinding(
            agent="document",
            status=status,
            summary="Required document indicators found." if not missing else "Missing: " + ", ".join(missing),
            confidence=0.95,
            data={"identity_present": has_identity, "income_present": has_income, "missing": missing},
        )
