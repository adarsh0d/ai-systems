from app.infrastructure.database import init_db
from app.rag.service import LoanRagService

if __name__ == "__main__":
    init_db()
    rag = LoanRagService()
    print(f"Database initialized. Loaded {len(rag.chunks)} policy chunks. Evals: {rag.evaluate()}")
