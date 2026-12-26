from app.domain.models import LoanApplication, AgentFinding


class RiskAgent:
    """Deterministic arithmetic only; the threshold is illustrative, not lending advice."""
    REVIEW_THRESHOLD = 0.40

    def run(self, application: LoanApplication) -> AgentFinding:
        dti = application.monthly_obligations / application.monthly_income
        return AgentFinding(
            agent="risk",
            status="review" if dti > self.REVIEW_THRESHOLD else "within_demo_threshold",
            summary=f"Calculated monthly debt-to-income ratio: {dti:.1%}.",
            confidence=1.0,
            data={"dti": round(dti, 4), "illustrative_review_threshold": self.REVIEW_THRESHOLD},
        )
