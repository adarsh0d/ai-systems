"""Step 06 — Control execution.

The model proposes; backend code decides. Tool calls are checked against an
allow-list, argument schema, caller role and business limits before they
run. Side effects above a risk threshold need a human approval bound to the
exact payload hash, so an approval cannot be replayed onto a different
action.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Callable

from .ai_layer import OutputSchema, SchemaError
from .boundaries import Forbidden, Principal, Role


@dataclass
class Tool:
    name: str
    handler: Callable[..., dict]
    args_schema: OutputSchema
    minimum_role: Role = Role.OPERATOR
    side_effecting: bool = False
    approval_threshold: float | None = None  # amount above which a human must approve


@dataclass
class Approval:
    payload_hash: str
    approver: str
    used: bool = False


def payload_hash(tool_name: str, args: dict) -> str:
    canonical = json.dumps({"tool": tool_name, "args": args}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass
class ToolGateway:
    tools: dict[str, Tool] = field(default_factory=dict)
    approvals: dict[str, Approval] = field(default_factory=dict)
    audit: list[dict] = field(default_factory=list)

    def register(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def approve(self, tool_name: str, args: dict, approver: Principal) -> str:
        approver.require(Role.ADMIN)
        digest = payload_hash(tool_name, args)
        self.approvals[digest] = Approval(digest, approver.user_id)
        return digest

    def call(self, principal: Principal, tool_name: str, args: dict) -> dict:
        tool = self.tools.get(tool_name)
        if tool is None:
            raise Forbidden(f"tool {tool_name!r} is not on the allow-list")
        principal.require(tool.minimum_role)
        try:
            args = tool.args_schema.validate(args)
        except SchemaError as exc:
            raise Forbidden(f"invalid tool arguments: {exc}") from exc
        if tool.approval_threshold is not None and args.get("amount", 0) > tool.approval_threshold:
            digest = payload_hash(tool_name, args)
            approval = self.approvals.get(digest)
            if approval is None or approval.used:
                raise Forbidden(
                    f"{tool_name} above {tool.approval_threshold} needs human approval "
                    "for this exact payload"
                )
            approval.used = True  # one approval, one execution
        result = tool.handler(**args)
        self.audit.append({
            "tenant_id": principal.tenant_id,
            "user_id": principal.user_id,
            "tool": tool_name,
            "args": args,
            "side_effecting": tool.side_effecting,
        })
        return result
