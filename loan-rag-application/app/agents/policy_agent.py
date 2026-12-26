from app.domain.models import AgentFinding, Evidence, LoanApplication
from app.rag.service import LoanRagService, RagQueryIn


class PolicyAgent:
    """Policy evidence via the tool gateway -> hybrid RAG with citations.
    Tenant scope comes from the authenticated tool context."""

    def __init__(self, rag: LoanRagService):
        self.rag = rag

    def run(self, application: LoanApplication, tenant_id: str = "demo-bank",
            gateway=None, context=None) -> AgentFinding:
        query = (
            "loan eligibility income obligations debt to income "
            f"requested amount documentation {application.monthly_income} "
            f"{application.monthly_obligations}"
        )
        if gateway is not None and context is not None:
            result = gateway.execute(
                "policy_search", {"question": query, "role": "reviewer"}, context,
                idempotency_key=f"{context.idempotency_prefix}:policy_search",
            )
        else:
            result = self.rag.query(RagQueryIn(question=query),
                                    tenant_id=tenant_id, role="reviewer")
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
            data={"retrieval_mode": "hybrid_bm25_hashing_vector",
                  "evidence_count": len(evidence),
                  "corpus_version": result["corpus_version"],
                  "generation": result.get("generation", {}),
                  "injection_chunks_excluded": result.get("injection_chunks_excluded", 0)},
        )
