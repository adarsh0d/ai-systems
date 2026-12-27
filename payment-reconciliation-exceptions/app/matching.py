"""Deterministic matching. Code decides match / exception; the model never does."""
from __future__ import annotations
import hashlib, re
from datetime import date
from .models import ExceptionKind, LedgerEntry, Settlement

def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())

def mask_account(ref: str) -> str:
    digits = re.sub(r"\D", "", ref or "")
    return f"acct ****{digits[-4:]}" if len(digits) >= 4 else "acct ****"

def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days

def reconcile(ledger: list[LedgerEntry], settlements: list[Settlement]) -> dict:
    """Exact reference first, then amount+counterparty within a date window.
    Returns matched pairs and typed exceptions with evidence ids."""
    matched, exceptions = [], []
    used: set[str] = set()
    by_ref: dict[str, list[Settlement]] = {}
    for s in settlements:
        by_ref.setdefault(norm(s.reference), []).append(s)

    def exc(kind, led, settles, detail, action, amount):
        key = hashlib.sha256(f"{kind}|{led.entry_id if led else ''}|"
                             f"{','.join(s.settlement_id for s in settles)}".encode()).hexdigest()[:12]
        evidence = ([f"ev-ledger-{led.entry_id}"] if led else []) + \
                   [f"ev-settle-{s.settlement_id}" for s in settles] + ["ev-policy-fees"]
        exceptions.append({
            "exception_id": f"exc-{key}", "kind": kind.value,
            "ledger_id": led.entry_id if led else None,
            "settlement_ids": [s.settlement_id for s in settles],
            "detail": detail, "proposed_action": action,
            "adjustment_cents": amount, "evidence_ids": evidence,
            "status": "pending_human_review", "version": 1,
        })

    for led in ledger:
        cands = [s for s in by_ref.get(norm(led.reference), []) if s.settlement_id not in used]
        if not cands:  # amount + counterparty + 5-day window fallback
            cands = [s for s in settlements if s.settlement_id not in used
                     and s.amount_cents + s.fee_cents == led.amount_cents
                     and norm(s.counterparty) == norm(led.counterparty)
                     and abs(_days(led.due_date, s.settled_date)) <= 5]
        if not cands:
            exc(ExceptionKind.missing_settlement, led, [],
                f"No settlement for {led.reference} ${led.amount_cents/100:,.2f}",
                "accrue_receivable_and_chase", led.amount_cents)
            continue
        s = cands[0]; used.add(s.settlement_id)
        # duplicates of the same reference
        for dup in cands[1:]:
            used.add(dup.settlement_id)
            exc(ExceptionKind.duplicate_settlement, led, [s, dup],
                f"Reference {led.reference} settled twice (${dup.amount_cents/100:,.2f} duplicate)",
                "reverse_duplicate_settlement", -dup.amount_cents)
        if s.currency != led.currency:
            exc(ExceptionKind.currency_mismatch, led, [s],
                f"Ledger {led.currency} vs settlement {s.currency} for {led.reference}",
                "hold_for_fx_review", 0)
        elif s.amount_cents + s.fee_cents == led.amount_cents and s.fee_cents:
            exc(ExceptionKind.amount_mismatch, led, [s],
                f"Settled ${s.amount_cents/100:,.2f} + fee ${s.fee_cents/100:,.2f} = ledger ${led.amount_cents/100:,.2f}",
                "write_off_processor_fee", -s.fee_cents)
        elif s.amount_cents != led.amount_cents:
            exc(ExceptionKind.amount_mismatch, led, [s],
                f"Ledger ${led.amount_cents/100:,.2f} vs settled ${s.amount_cents/100:,.2f}",
                "hold_for_review", s.amount_cents - led.amount_cents)
        elif _days(led.due_date, s.settled_date) > 5:
            exc(ExceptionKind.late_settlement, led, [s],
                f"Settled {_days(led.due_date, s.settled_date)} days after due date",
                "flag_late_payment_terms", 0)
        else:
            matched.append({"ledger_id": led.entry_id, "settlement_id": s.settlement_id,
                            "amount_cents": led.amount_cents, "rule": "exact_reference_amount"})
    for s in settlements:
        if s.settlement_id not in used:
            exc(ExceptionKind.unexpected_settlement, None, [s],
                f"Settlement {s.reference} ${s.amount_cents/100:,.2f} has no ledger entry",
                "hold_as_unapplied_cash", s.amount_cents)
    return {"matched": matched, "exceptions": exceptions,
            "summary": {"ledger": len(ledger), "settlements": len(settlements),
                        "matched": len(matched), "exceptions": len(exceptions)}}
