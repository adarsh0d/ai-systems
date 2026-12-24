"""Model layer. Demo mode: simulated streaming model, free, no API key.
LLM mode: OpenAI-compatible streaming when OPENAI_API_KEY is set.
Both yield text chunks; the caller streams them to the client as SSE.

Tool calling follows the same split: the model *asks* for a tool
(`request_tool_calls`), our code checks and runs it (app/tools.py) and
returns the result into the prompt, then the model streams its reply.
In LLM mode the ask is a real OpenAI-compatible tool call; in demo
mode the simulated model asks for `get_order` when the customer asks
to check/look up/track an order, so the whole loop runs offline.
"""
import asyncio, json, os, re
from typing import AsyncIterator

MODE = "llm" if os.getenv("OPENAI_API_KEY") else "demo"

_TOOL_TRIGGERS = ("check my order", "check the order", "check order",
                  "look up my order", "lookup my order", "order status",
                  "status of my order", "status of order",
                  "where is my order", "track my order", "track order")


def _last_user(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return m.get("content") or ""
    return ""


def _known_order(messages: list[dict]) -> str | None:
    context = " ".join(m.get("content") or "" for m in messages)
    m = re.search(r"order is #([A-Z]?-?\d+)", context)
    return m.group(1) if m else None


async def request_tool_calls(messages: list[dict]) -> list[dict]:
    """Ask the model whether it wants a tool. Returns tool requests:
    [{"name": "get_order", "arguments": {"order_id": ...}, "id"?}].
    Executing them (with ownership checks) is app/tools.py's job."""
    if MODE == "llm":
        return await _llm_tool_calls(messages)
    last = _last_user(messages).lower()
    explicit = re.search(r"order (?:number )?(?:is )?(?:#)?([A-Z]?-?\d{3,})",
                         last)
    order_id = explicit.group(1) if explicit else _known_order(messages)
    # A resolution proposal: the model proposes, backend validates and
    # a human approves -- the proposal itself executes nothing.
    if "propose" in last and order_id:
        action = "refund" if "refund" in last else "replacement"
        return [{"name": "propose_resolution",
                 "arguments": {"order_id": order_id, "action": action}}]
    if not any(trigger in last for trigger in _TOOL_TRIGGERS):
        return []
    if not order_id:
        return []
    return [{"name": "get_order", "arguments": {"order_id": order_id}}]


async def _llm_tool_calls(messages: list[dict]) -> list[dict]:
    import httpx
    from .tools import TOOL_SCHEMAS
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    payload = {"model": model, "messages": messages, "tools": TOOL_SCHEMAS,
               "tool_choice": "auto"}
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
            json=payload)
        resp.raise_for_status()
        message = resp.json()["choices"][0]["message"]
    requests = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        try:
            arguments = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            arguments = {}
        requests.append({"id": call.get("id"), "name": fn.get("name"),
                         "arguments": arguments})
    return requests


def _tool_results(messages: list[dict]) -> list[dict]:
    results = []
    for m in messages:
        content = m.get("content") or ""
        if m.get("role") == "tool":
            try:
                results.append(json.loads(content))
            except json.JSONDecodeError:
                pass
        elif content.startswith("Tool result ("):
            # Tool results arrive fenced as untrusted data; the JSON
            # payload follows the label.
            try:
                results.append(json.loads(content[content.index("{"):]))
            except (json.JSONDecodeError, ValueError):
                pass
    return results


def _demo_reply(messages: list[dict]) -> str:
    system = next((m["content"] for m in messages
                   if m["role"] == "system"), "")
    # Facts live after the rules in the system prompt.
    summary = system.split("Known about the customer: ", 1)[-1] \
        if "Known about the customer: " in system else ""
    last = _last_user(messages).lower()
    context = summary + " " + " ".join(
        m.get("content") or "" for m in messages if m.get("role") == "user")
    name = re.search(r"customer is ([A-Z][a-z]+)|my name is ([A-Z][a-z]+)",
                     context)
    name = (name.group(1) or name.group(2)) if name else None
    order = re.search(
        r"order is #([A-Z]?-?\d+)|order (?:number )?(?:is )?(?:#)?([A-Z]?-?\d{3,})",
        context, re.I)
    order = (order.group(1) or order.group(2)) if order else None
    issue = re.search(r"issue is ([a-z][a-z ]+?)(?:;|\.|$)", summary)
    wants = re.search(r"wants a (replacement|refund|exchange)", summary)
    approval = re.search(
        r"Approval: (replacement|refund) (pending|approved|rejected)",
        " ".join(m.get("content") or "" for m in messages))

    parts: list[str] = []
    for result in _tool_results(messages):
        if result.get("proposal"):
            parts.append(
                f"I have proposed a {result['proposal']['action']} for "
                f"order #{result['proposal']['order_id']}. A person "
                f"must approve that exact request before anything is "
                f"saved or executed.")
        elif result.get("error"):
            parts.append(f"I checked, but I cannot access that order: "
                         f"{result['error']}.")
        elif result.get("order_id"):
            parts.append(
                f"I checked order #{result['order_id']}: "
                f"{result.get('product')}, ${result.get('amount_paid'):g}, "
                f"status {result.get('status')}.")

    if any(k in last for k in ("what is my order", "which order", "my issue",
                               "what did i", "remember")):
        if order:
            bits = f"Order #{order}"
            if issue:
                bits += f", issue: {issue.group(1).strip()}"
            if wants:
                bits += f", and you asked for a {wants.group(1)}"
            parts.append(f"{bits}. I kept that in my summary even after the "
                         f"early messages were folded away, {name or 'there'}.")
        elif not parts:
            parts.append("I do not have your order number yet. "
                         "Could you share it?")
    elif "replacement" in last or "refund" in last or "exchange" in last:
        choice = wants.group(1) if wants else "request"
        parts.append(f"Noted{name and ', ' + name or ''}. I have linked "
                     f"your {choice} choice to order #{order or 'pending'} "
                     f"and saved it in the case summary.")
        if approval and approval.group(2) == "pending":
            parts.append(f"Your {approval.group(1)} request is waiting for "
                         f"a person to approve it; it is only saved once "
                         f"they do.")
        elif approval and approval.group(2) == "approved":
            parts.append(f"Your {approval.group(1)} request has been "
                         f"approved by a person and saved.")
    elif name and ("hello" in last or "hi" in last):
        parts.append(f"Hello {name}. I can see order #{order or 'pending'}. "
                     f"How can I help with it?")
    elif parts:
        pass  # tool result alone answers the question
    elif summary:
        facts = summary.rstrip(".")
        parts.append(f"Noted. Case summary so far: {facts}. Keep chatting "
                     f"and watch the memory panel, then ask me about "
                     f"your order.")
    else:
        parts.append("Thanks for contacting support. Tell me your name, "
                     "order number and the issue, then chat for a while "
                     "and ask me to recall it.")
    return " ".join(parts)


async def stream_reply(messages: list[dict]) -> AsyncIterator[str]:
    if MODE == "llm":
        async for chunk in _stream_llm(messages):
            yield chunk
        return
    text = _demo_reply(messages)
    for word in text.split(" "):
        yield word + " "
        # Simulated token streaming (tests set DEMO_TOKEN_DELAY=0).
        await asyncio.sleep(float(os.getenv("DEMO_TOKEN_DELAY", "0.03")))


async def _stream_llm(messages: list[dict]) -> AsyncIterator[str]:
    import httpx
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    # messages already carry rules + known facts + recent chat (and any
    # tool results our code returned) -- see Conversation.prompt_messages.
    payload = {"model": model, "stream": True, "messages": messages}
    async with httpx.AsyncClient(timeout=60) as client:
        async with client.stream("POST", f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: ") or line.strip() == "data: [DONE]":
                    continue
                delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
                if delta:
                    yield delta
