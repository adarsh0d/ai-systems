import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.memory import Conversation, extract_facts, MAX_RECENT_TURNS
from app.model import stream_reply

CASE = ("Hi, my name is Adarsh. My order number is 1042. I ordered wireless "
        "headphones, paid $129. The issue is left earbud is not working. "
        "I want a replacement.")

def fill(conv, n=14):
    conv.add("user", CASE)
    conv.add("assistant", "Sorry to hear that. I have opened your case.")
    for i in range(n):
        conv.add("user", f"Question {i} about warranty and delivery options.")
        conv.add("assistant", f"Answer {i}.")

def test_case_facts_extracted():
    facts = extract_facts(CASE)
    assert "customer is Adarsh" in facts
    assert "order is #1042" in facts
    assert "ordered wireless headphones" in facts
    assert "issue is left earbud is not working" in facts
    assert "wants a replacement" in facts

def test_summary_keeps_case_after_overflow():
    conv = Conversation("t1"); fill(conv)
    stats = conv.stats()
    assert stats["turns_folded_into_summary"] > 0
    assert "customer is Adarsh" in stats["summary"]
    assert "order is #1042" in stats["summary"]
    assert "left earbud is not working" in stats["summary"]
    assert len(conv.prompt_messages()) <= MAX_RECENT_TURNS + 1

def test_recall_order_and_issue_after_truncation():
    conv = Conversation("t2"); fill(conv)
    conv.add("user", "What is my order and my issue?")
    reply = "".join(asyncio.run(_collect(conv.prompt_messages())))
    assert "1042" in reply
    assert "left earbud" in reply
    assert "replacement" in reply

async def _collect(messages):
    return [c async for c in stream_reply(messages)]

def test_streaming_chunks_in_order():
    conv = Conversation("t3")
    conv.add("user", "Hello, I need help with my order")
    chunks = asyncio.run(_collect(conv.prompt_messages()))
    assert len(chunks) > 3
    assert "".join(chunks).strip()
    assert chunks[0].strip()

def test_no_summary_before_overflow():
    conv = Conversation("t4")
    conv.add("user", CASE)
    assert conv.stats()["turns_folded_into_summary"] == 0
    assert conv.prompt_messages()[-1]["content"] == CASE
