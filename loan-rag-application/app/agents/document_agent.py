from app.domain.models import AgentFinding, LoanApplication


class DocumentAgent:
    """Demo document checks via the tool gateway. Real PDF extraction/OCR
    is intentionally an adapter point behind the same tool contract."""

    def run(self, application: LoanApplication, gateway=None, context=None) -> AgentFinding:
        if gateway is not None and context is not None:
            data = gateway.execute(
                "document_indicator_check",
                {"documents": application.documents,
                 "document_text": application.document_text},
                context,
                idempotency_key=f"{context.idempotency_prefix}:document_indicator_check",
            )
        else:  # direct unit-test use without the runtime
            from app.runtime.tool_definitions import DocumentCheckIn, _document_check
            from app.runtime.tools import ToolContext
            data = _document_check(
                DocumentCheckIn(documents=application.documents,
                                document_text=application.document_text),
                ToolContext(tenant_id="demo-bank", agent="document"),
            )
        missing = data["missing"]
        return AgentFinding(
            agent="document",
            status="complete" if not missing else "needs_information",
            summary="Required document indicators found." if not missing
                    else "Missing: " + ", ".join(missing),
            confidence=0.95,
            data=data,
        )
