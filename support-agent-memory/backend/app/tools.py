"""Tool proposals: the model proposes, the backend decides.

The model never touches the order registry or the replacement service
directly. It emits a tool *proposal* ({"name": "get_order",
"arguments": {"order_id": "1042"}}); this module validates it before
anything runs:
1. schema   -- allowlisted name, allow-listed argument names only
               (any extra/non-allowlisted argument is rejected before
               validation), strict pydantic arguments;
2. auth     -- a verified customer identity is required, and the
               order must belong to that customer (ownership query on
               order+customer);
3. business -- when the chat is bound to a case, the tool may only
               touch that case's order; a resolution proposal is only
               ever a proposal: it opens a human approval and executes
               nothing by itself.

Every outcome is recorded on the turn trace (`tools_used`), including
blocked attempts. Tool *outputs* are treated as untrusted data: only
allow-listed result fields are handed back, instruction-shaped spans
(prompt injection in a product name, a note field, an error message)
are stripped and PII is redacted (`sanitize_tool_output`), and
nothing in a tool result is ever executed -- execution only happens
through this validated proposal path plus human approval. Blocked /
error results contain no order details, and a tool that raises
unexpectedly returns a generic sanitized error, not its raw message.
"""
import time
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .cases import OrderLookupError, lookup_order
from .guardrails import sanitize_tool_output


class GetOrderArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^[A-Z]?-?\d{3,}$")


class ProposeResolutionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^[A-Z]?-?\d{3,}$")
    action: Literal["replacement", "refund"]


_ARG_MODELS = {"get_order": GetOrderArgs,
               "propose_resolution": ProposeResolutionArgs}

# Allow-listed tool arguments: the only argument names each tool may
# be called with. Anything else (admin flags, amounts, customer ids
# the model invents, ...) is rejected outright, before pydantic.
ALLOWED_TOOL_ARGUMENTS = {
    "get_order": frozenset({"order_id"}),
    "propose_resolution": frozenset({"order_id", "action"}),
}

# Allow-listed tool *output* fields: only these survive into the
# result handed back to the model. Extra fields a service returns
# (notes, instructions, internal flags) are dropped, then the rest
# is injection/PII-sanitized.
_ALLOWED_ORDER_FIELDS = ("order_id", "customer_id", "product",
                         "amount_paid", "currency", "status", "sku")


def _allowlisted_order(order: dict) -> dict:
    return {k: order[k] for k in _ALLOWED_ORDER_FIELDS if k in order}

# OpenAI-compatible tool schemas handed to the model in LLM mode.
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Look up one of this customer's orders by "
                           "order id (product, amount paid, delivery "
                           "status).",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"], "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_resolution",
            "description": "Propose a replacement or refund for this "
                           "customer's order. This only opens a human "
                           "approval; it never executes anything.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "action": {"type": "string",
                               "enum": ["replacement", "refund"]}},
                "required": ["order_id", "action"],
                "additionalProperties": False,
            },
        },
    },
]


def _outcome(name, order_id, status, result, started):
    # Tool output is untrusted: strip instruction-shaped spans and
    # redact PII before it is stored, traced or handed to the model.
    clean, blocked = sanitize_tool_output(result)
    return {"name": name, "order_id": order_id, "status": status,
            "result": clean,
            "injection_blocked": blocked,
            "duration_ms": round((time.monotonic() - started) * 1000, 2)}


def execute_tool(request: dict, customer_id: str | None, *,
                 case_order_id: str | None = None,
                 order_lookup: Callable | None = None) -> dict:
    """Validate + authorise + run one model tool proposal.

    Returns {"name", "order_id", "status", "result", "duration_ms"}
    with status ok | proposed | blocked | error. `order_lookup` lets
    the caller inject the DB ownership query; it must raise
    OrderLookupError (404 unknown / 403 not theirs) like
    cases.lookup_order.
    """
    started = time.monotonic()
    request = request or {}
    name = request.get("name")
    # 1. Schema: allowlist + strict pydantic arguments.
    model = _ARG_MODELS.get(name)
    if model is None:
        return _outcome(name, None, "error",
                        {"error": f"unknown tool: {name}"}, started)
    arguments = request.get("arguments")
    if not isinstance(arguments, dict):
        return _outcome(name, None, "error",
                        {"error": f"invalid {name} arguments"}, started)
    # Allow-listed arguments only: extra/non-allowlisted names are
    # rejected (names only in the error, never their values).
    extra = sorted(set(arguments) - ALLOWED_TOOL_ARGUMENTS[name])
    if extra:
        return _outcome(name, None, "error",
                        {"error": f"non-allowlisted {name} arguments: "
                                  + ", ".join(extra)}, started)
    try:
        args = model(**arguments)
    except ValidationError:
        return _outcome(name, None, "error",
                        {"error": f"invalid {name} arguments"}, started)
    # 2. Auth: no verified identity, no tool execution.
    if not customer_id:
        return _outcome(name, args.order_id, "blocked",
                        {"error": "tool requires a verified customer"},
                        started)
    lookup = order_lookup or lookup_order
    try:
        order = lookup(args.order_id, customer_id)
    except OrderLookupError as exc:
        # Unknown order = failed tool; another customer's = safety block.
        status = "error" if exc.status == 404 else "blocked"
        return _outcome(name, args.order_id, status,
                        {"error": str(exc)}, started)
    except Exception:
        # Failed tool: a generic sanitized error. The raw exception
        # text is untrusted (it can carry PII or injected
        # instructions) and never reaches the model or the trace.
        return _outcome(name, args.order_id, "error",
                        {"error": "tool failed; no order details "
                                  "available"}, started)
    # 3. Business rules: a case-bound chat may only touch its own
    # case's order, even if the customer owns other orders too.
    if case_order_id and args.order_id != case_order_id:
        return _outcome(
            name, args.order_id, "blocked",
            {"error": "tool order does not match this case's order"},
            started)
    order_raw = order.public() if hasattr(order, "public") else dict(order)
    order_public = _allowlisted_order(order_raw)
    if name == "propose_resolution":
        # A proposal, never an execution: the caller opens a pending
        # human approval for exactly this action/order.
        return _outcome(name, args.order_id, "proposed", {
            "proposal": {"action": args.action, "order_id": args.order_id,
                         "customer_id": customer_id},
            "requires_human_approval": True, "executed": False,
            "order": order_public}, started)
    return _outcome(name, args.order_id, "ok", order_public, started)
