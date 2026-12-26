from app.domain.models import AgentFinding, LoanApplication


class RiskAgent:
    """Deterministic arithmetic only, via the tool gateway; the threshold
    is illustrative, not lending advice."""
    REVIEW_THRESHOLD = 0.40

    def run(self, application: LoanApplication, gateway=None, context=None) -> AgentFinding:
        payload = {"monthly_income": application.monthly_income,
                   "monthly_obligations": application.monthly_obligations}
        if gateway is not None and context is not None:
            data = gateway.execute(
                "dti_calculator", payload, context,
                idempotency_key=f"{context.idempotency_prefix}:dti_calculator",
            )
        else:
            data = {"dti": round(application.monthly_obligations
                                 / application.monthly_income, 4)}
        dti = data["dti"]
        return AgentFinding(
            agent="risk",
            status="review" if dti > self.REVIEW_THRESHOLD else "within_demo_threshold",
            summary=f"Calculated monthly debt-to-income ratio: {dti:.1%}.",
            confidence=1.0,
            data={"dti": dti, "illustrative_review_threshold": self.REVIEW_THRESHOLD},
        )
