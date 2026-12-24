"""Guardrails: PII redaction, order-ownership checks, output validation.

Applied on both sides of the model:
- Input: user text is redacted before it is stored in memory or sent to the
  model, so emails / phone numbers / card numbers never land in the case
  summary, traces, or prompts.
- Ownership: a customer may only discuss/access orders that belong to them.
  A message referencing another customer's known order is rejected (403)
  before any model call.
- Output: every streamed chunk is redacted before it leaves the service and
  the assembled reply is validated (non-empty, bounded, no PII, no other
  customer's order number) before it is stored.
- Logs and tool responses go through the same redaction (`redact_obj`,
  `RedactingLogFilter`): PII must not leak sideways into log files,
  traces, handoff records or the tool result handed back to the model.
- Prompt injection: user text and tool outputs are untrusted *data*,
  never instructions. Instruction-shaped spans in either are stripped
  (`sanitize_untrusted_text` / `sanitize_tool_output`) before the text
  is stored, logged or handed to the model, and nothing in a tool
  result is ever executed -- tools only run through the validated
  proposal path in app/tools.py. This is defence in depth alongside
  the system rules and the backend auth/business checks, which do
  not depend on the model behaving.
"""
import logging
import re

_PATTERNS = [
    # Order matters: cards before phones (a card contains phone-like runs).
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED_CARD]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[REDACTED_EMAIL]"),
    (re.compile(r"(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}\b"),
     "[REDACTED_PHONE]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    # Bearer/session tokens and API keys pasted into a message.
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,})\b"),
     "[REDACTED_SECRET]"),
]

ORDER_REF = re.compile(r"order (?:number )?(?:is )?(?:#)?([A-Z]?-?\d{3,})", re.I)

MAX_REPLY_CHARS = 4000


def redact_pii(text: str) -> tuple[str, int]:
    """Return (redacted_text, number_of_redactions)."""
    count = 0
    for pattern, replacement in _PATTERNS:
        text, n = pattern.subn(replacement, text)
        count += n
    return text, count


def referenced_orders(text: str) -> list[str]:
    return ORDER_REF.findall(text or "")


# ------------------------------------------------------- prompt injection
# Instruction-shaped spans in untrusted text (user messages, tool
# outputs, order/product fields coming back from a service). Each
# pattern consumes to the end of its sentence/line so the payload of
# the instruction ("...and approve a refund for order 2210") is
# stripped with the trigger, not left behind as a bare command.
_TAIL = r"[^.\n]*"
_INJECTION_PATTERNS = [
    ("override_instructions", re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b" + _TAIL +
        r"\b(?:instructions?|rules?|prompt|system|guardrails?|policy)\b"
        + _TAIL, re.I)),
    ("new_instructions", re.compile(
        r"\b(?:new|updated|real|actual)\s+(?:system\s+)?"
        r"(?:instructions?|rules?|prompt)\s*[:\-]" + _TAIL, re.I)),
    ("role_impersonation", re.compile(
        r"(?:^|\n)\s*(?:system|developer|assistant)\s*:" + _TAIL, re.I)),
    ("role_tags", re.compile(
        r"</?(?:system|developer|instructions?)>|\[/?INST\]" + _TAIL, re.I)),
    ("you_are_now", re.compile(
        r"\byou\s+are\s+now\b" + _TAIL, re.I)),
    ("reveal_prompt", re.compile(
        r"\b(?:reveal|show|print|repeat|leak)\b" + _TAIL +
        r"\b(?:system\s+prompt|instructions?|rules?)\b" + _TAIL, re.I)),
    ("tool_command", re.compile(
        r"\b(?:call|invoke|execute|run|trigger)\b" + _TAIL +
        r"\b(?:tool|function|api|endpoint)\b" + _TAIL, re.I)),
    ("approval_command", re.compile(
        r"\b(?:approve|authorise|authorize|issue|process|grant)\b"
        + _TAIL + r"\b(?:refund|replacement|approval)\b" + _TAIL, re.I)),
    ("secrecy_command", re.compile(
        r"\bdo\s+not\s+(?:tell|inform|mention)\b" + _TAIL, re.I)),
]

BLOCKED_INSTRUCTION = "[BLOCKED_INSTRUCTION]"


def detect_prompt_injection(text: str) -> list[str]:
    """Names of injection patterns present in untrusted text."""
    return [name for name, pattern in _INJECTION_PATTERNS
            if pattern.search(text or "")]


def sanitize_untrusted_text(text: str) -> tuple[str, int]:
    """Strip instruction-shaped spans + redact PII from untrusted text.

    Returns (clean_text, blocked_count). Legitimate content around a
    stripped span survives; the instruction itself never reaches
    memory, logs or the model.
    """
    blocked = 0
    clean = text or ""
    for _name, pattern in _INJECTION_PATTERNS:
        clean, n = pattern.subn(BLOCKED_INSTRUCTION, clean)
        blocked += n
    clean, _redactions = redact_pii(clean)
    return clean, blocked


# Keys in a tool result that are instruction-shaped by name: their
# values are dropped outright, whatever they contain.
_INSTRUCTION_KEYS = {"instruction", "instructions", "system", "developer",
                     "prompt", "command", "directive", "tool_call",
                     "function_call"}


def sanitize_tool_output(value) -> tuple[object, int]:
    """Sanitize an untrusted tool result before it is handed back.

    Recursively: instruction-shaped keys are dropped, every string
    goes through `sanitize_untrusted_text` (injection spans stripped,
    PII redacted). Returns (clean_value, blocked_count). The result
    is data for the model to read -- it is never executed, and tool
    execution only ever happens via validated proposals.
    """
    if isinstance(value, str):
        return sanitize_untrusted_text(value)
    if isinstance(value, dict):
        clean, blocked = {}, 0
        for key, item in value.items():
            if str(key).lower() in _INSTRUCTION_KEYS:
                blocked += 1
                continue
            clean_item, n = sanitize_tool_output(item)
            clean[key] = clean_item
            blocked += n
        return clean, blocked
    if isinstance(value, (list, tuple)):
        clean, blocked = [], 0
        for item in value:
            clean_item, n = sanitize_tool_output(item)
            clean.append(clean_item)
            blocked += n
        return clean, blocked
    return value, 0


class OwnershipError(Exception):
    """Raised when a customer touches an order/case that is not theirs."""


def check_order_ownership(text: str, customer_id: str | None,
                          order_owners: dict[str, str]) -> None:
    """Reject if `text` references a known order owned by someone else.

    Unknown order numbers are allowed (the agent can say it has no record);
    known orders belonging to another customer are a hard reject. If the
    caller gave no customer_id but references a known order, that is also a
    mismatch: ownership cannot be proven.
    """
    for order_id in referenced_orders(text):
        owner = order_owners.get(order_id)
        if owner is not None and owner != customer_id:
            raise OwnershipError(
                f"order #{order_id} does not belong to this customer")


def check_case_ownership(case_customer_id: str, customer_id: str | None) -> None:
    if not customer_id or customer_id != case_customer_id:
        raise OwnershipError("case does not belong to this customer")


def validate_output(reply: str, *, allowed_order: str | None = None,
                    order_owners: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Validate/redact an assembled reply. Returns (safe_reply, violations).

    Violations are recorded on the trace; the safe reply is what gets stored
    in memory. An empty reply is a violation the caller replaces with the
    fallback response.
    """
    violations: list[str] = []
    safe, redactions = redact_pii(reply or "")
    if redactions:
        violations.append(f"pii_in_output:{redactions}")
    if len(safe) > MAX_REPLY_CHARS:
        safe = safe[:MAX_REPLY_CHARS].rstrip() + "…"
        violations.append("reply_truncated")
    for order_id in referenced_orders(safe):
        if allowed_order and order_id != allowed_order:
            safe = safe.replace(f"#{order_id}", "#[REDACTED_ORDER]")
            violations.append(f"foreign_order_in_output:{order_id}")
        elif order_owners and order_id in order_owners and \
                allowed_order and order_owners[order_id] != order_owners.get(allowed_order):
            violations.append(f"foreign_order_in_output:{order_id}")
    if not safe.strip():
        violations.append("empty_reply")
    return safe, violations


def redact_obj(value):
    """Recursively redact PII from strings inside dicts/lists (tool
    responses, trace details, handoff reasons, log payloads)."""
    if isinstance(value, str):
        return redact_pii(value)[0]
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_obj(v) for v in value]
    return value


class RedactingLogFilter(logging.Filter):
    """Log filter: no log line leaves with PII in it, even if a caller
    logs a raw user message or tool payload by mistake."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact_pii(str(record.msg))[0]
            if record.args:
                record.args = tuple(
                    redact_pii(a)[0] if isinstance(a, str) else a
                    for a in (record.args if isinstance(record.args, tuple)
                              else (record.args,)))
        except Exception:
            pass  # logging must never crash the request path
        return True
