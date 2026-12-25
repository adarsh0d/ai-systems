"""Golden evals for the Loan Document Checker.

Each case: documents in -> expected flag codes out. An eval passes only if
the exact flag set matches. Run: python -m evals.loan_checker_evals
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.loan_checker import cross_check, extract_fields  # noqa: E402

PAYSLIP_OK = "Employee: Priya Sharma\nEmployer: Northwind Health\nMonthly Gross: $6,500\nPay Date: 2026-12-01"
ID_OK = "Full Name: Priya Sharma\nDate: 2026-01-15"
BANK_OK = "Account Holder: Priya Sharma\nAccount Number: 123456789\nTotal Credits: $6,450\nStatement Date: 2026-12-05"

CASES = [
    {"name": "clean pack passes", "declared": ("Priya Sharma", 6500),
     "docs": {"payslip": PAYSLIP_OK, "id": ID_OK, "bank_statement": BANK_OK},
     "expect": []},
    {"name": "name mismatch caught", "declared": ("Priya Sharma", 6500),
     "docs": {"payslip": PAYSLIP_OK.replace("Priya Sharma", "Priya S. Verma"),
              "id": ID_OK, "bank_statement": BANK_OK},
     "expect": ["name_mismatch"]},
    {"name": "inflated declared income caught", "declared": ("Priya Sharma", 9000),
     "docs": {"payslip": PAYSLIP_OK, "id": ID_OK, "bank_statement": BANK_OK},
     "expect": ["income_mismatch"]},
    {"name": "missing bank statement flagged", "declared": ("Priya Sharma", 6500),
     "docs": {"payslip": PAYSLIP_OK, "id": ID_OK},
     "expect": ["missing_document"]},
    {"name": "bank credits do not match payslip", "declared": ("Priya Sharma", 6500),
     "docs": {"payslip": PAYSLIP_OK, "id": ID_OK,
              "bank_statement": BANK_OK.replace("$6,450", "$3,100")},
     "expect": ["bank_credit_mismatch"]},
]


def run() -> tuple[int, int, list[str]]:
    lines, passed = [], 0
    for case in CASES:
        extracted = {t: extract_fields(t, text)[0] for t, text in case["docs"].items()}
        flags = cross_check(case["declared"][0], case["declared"][1], extracted)
        got = sorted(f["code"] for f in flags)
        ok = got == sorted(case["expect"])
        passed += ok
        lines.append(f"{'PASS' if ok else 'FAIL'}  {case['name']}: "
                     f"expected {case['expect']}, got {got}")
    return passed, len(CASES), lines


if __name__ == "__main__":
    passed, total, lines = run()
    print("\n".join(lines))
    print(f"{passed}/{total} evals passed")
    raise SystemExit(0 if passed == total else 1)
