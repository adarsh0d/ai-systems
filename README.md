# AI Systems

Production-style AI systems for working developers, each built with **Next.js + Python (FastAPI)**.

The idea: you don't need to become an ML engineer to become an AI developer. You need to build dependable products around models — structured outputs, RAG, agents, evals, guardrails, observability, cost and latency.

## Systems

| System | What it teaches |
| --- | --- |
| [Invoice Extractor](./invoice-extractor) | Structured outputs as a contract, plus arithmetic validation before anything is stored |
| [Exactly-Once Tool Calling](./exactly-once-tool-calling) | Idempotency keys + execution ledger so agent retries never repeat a side effect |
| [Support Agent with Memory](./support-agent-memory) | Production-grade support agent: auth, idempotency, transactional outbox, tool gating, human approval, durable workflows, evals |
| [Enterprise AI Operations Platform](./enterprise-ai-systems) | One connected platform for invoice, support and loan workflows. Day 1: tenant-safe loan vault — session identity, RBAC, tenant isolation (cross-tenant 404, spoofed tenant 422), audit, honest LLM placeholder |
| [FDE AI Problem Framework](./fde-ai-problem-framework) | 10-step approach to an enterprise AI problem as runnable Python: evidence checklist, checkpointed state machine, idempotent side effects, golden-dataset evals |
| [Chunking Strategies](./chunking-strategies) | Six chunking strategies (fixed, recursive, semantic, structure-aware, parent-child, contextual) measured on the same corpus: recall@3, MRR and context cost per strategy |

More systems landing regularly: streaming chat with memory, semantic search, RAG with citations, tool-calling agents, evals, and more.

## Stack

- **Next.js** — product surface: UI, streaming, dashboards
- **Python / FastAPI** — AI service: model calls, RAG, agents, evals
- HTTP between them, Pydantic schemas as the contract

Each system runs free in demo mode with no API key, and switches to a real LLM when you add one.
