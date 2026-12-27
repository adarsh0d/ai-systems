"""Run the five Loan Review Copilot golden evals (offline, deterministic).

Usage: python scripts/run_copilot_evals.py
Exits non-zero if any case fails.
"""
import sys

from app.copilot.golden_evals import run_golden_evals


def main() -> int:
    result = run_golden_evals()
    print(f"Loan Review Copilot golden evals ({result['dataset']})")
    for case in result["cases"]:
        checklist = " ".join(
            f"{rule}={status}" for rule, status in case["checklist"].items())
        print(f"  {'PASS' if case['passed'] else 'FAIL'}  {case['case']:<36} "
              f"{checklist}  next={case['recommended_next_step']}  "
              f"brief={case['brief_version']}")
    print(f"{result['passed']}/{result['total']} golden evals passed; "
          f"gate {'PASSED' if result['gate_passed'] else 'FAILED'}")
    return 0 if result["gate_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
