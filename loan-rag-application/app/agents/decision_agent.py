from app.domain.models import AgentFinding


class DecisionAgent:
    def run(self, findings: list[AgentFinding]) -> AgentFinding:
        missing = []
        for finding in findings:
            missing.extend(finding.data.get("missing", []))
        # Copilot checklist flags (policy-as-code) route to the human
        # with the flagged rules named; they never auto-approve/reject.
        brief = next((f for f in findings if f.agent == "brief"), None)
        flagged_rules = []
        brief_version = None
        if brief is not None:
            flagged_rules = [item["rule"] for item in
                             brief.data.get("checklist", [])
                             if item["status"] == "flag"]
            brief_version = brief.data.get("brief_version")
        if missing:
            status = "needs_information"
            summary = "Request additional information before review."
        else:
            status = "pending_human_review"
            summary = ("Analysis completed. Route to an authorized human reviewer."
                       + (f" Flagged by policy checklist: {', '.join(flagged_rules)}."
                          if flagged_rules else ""))
        return AgentFinding(
            agent="decision",
            status=status,
            summary=summary,
            confidence=0.95,
            data={"approval_required": True, "missing_information": sorted(set(missing)),
                  "flagged_rules": flagged_rules, "brief_version": brief_version},
        )
