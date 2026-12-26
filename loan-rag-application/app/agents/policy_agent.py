from app.domain.models import Evidence, LoanApplication, AgentFinding
from app.rag.service import LoanRagService, RagQueryIn


class PolicyAgent:
    """Policy evidence comes from the loan RAG service (hybrid retrieval + citations)."""

    def __init__(self, rag: LoanRagService):
        self.rag = rag

    def run(self, application: LoanApplication, tenant_id: str = "demo-bank") -> AgentFinding:
        query = (
            "loan eligibility income obligations debt to income "
            f"requested amount documentation {application.monthly_income} "
            f"{application.monthly_obligations}"
        )
        result = self.rag.query(RagQueryIn(question=query), tenant_id=tenant_id, role="reviewer")
        evidence = [
            Evidence(source=c["document_id"], text=result["answer"][:500],
                     score=c["score"], chunk_id=c["chunk_id"])
            for c in result["citations"]
        ]
        return AgentFinding(
            agent="policy",
            status="evidence_found" if evidence else "insufficient_evidence",
            summary=(
                "Retrieved cited policy passages via hybrid RAG; human must verify applicability."
                if evidence else "No matching policy evidence was retrieved."
            ),
            confidence=0.65 if evidence else 0.0,
            evidence=evidence,
            data={"retrieval_mode": "hybrid_bm25_hashing_vector", "evidence_count": len(evidence),
                  "corpus_version": result["corpus_version"]},
        )
