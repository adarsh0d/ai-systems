"""Run the eval gate from CI: exits non-zero if the gate fails."""
import json
import sys

from app.infrastructure.database import init_db
from app.rag.service import LoanRagService
from app.runtime.evals import run_eval_suite


def main() -> int:
    init_db()
    result = run_eval_suite(LoanRagService())
    print(json.dumps(result, indent=2))
    return 0 if result["gate_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
