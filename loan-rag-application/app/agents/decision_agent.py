from app.domain.models import AgentFinding


class DecisionAgent:
    def run(self, findings: list[AgentFinding]) -> AgentFinding:
        missing = []
        for finding in findings:
            missing.extend(finding.data.get("missing", []))
        if missing:
            status = "needs_information"
            summary = "Request additional information before review."
        else:
            status = "pending_human_review"
            summary = "Analysis completed. Route to an authorized human reviewer."
        return AgentFinding(
            agent="decision",
            status=status,
            summary=summary,
            confidence=0.95,
            data={"approval_required": True, "missing_information": sorted(set(missing))},
        )
