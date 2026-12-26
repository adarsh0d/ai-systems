from app.domain.models import AgentFinding, LoanApplication


class ComplianceAgent:
    def run(self, application: LoanApplication, document_finding: AgentFinding) -> AgentFinding:
        missing = document_finding.data.get("missing", [])
        return AgentFinding(
            agent="compliance",
            status="needs_information" if missing else "human_verification_required",
            summary=(
                "Required evidence is missing."
                if missing else "Document indicators exist; authenticity and ownership still require human verification."
            ),
            confidence=0.9,
            data={"missing": missing, "human_verification_required": True},
        )
