# Changelog

Versioning follows Semantic Versioning. Each release lists what changed and what was verified.

## 0.1.3 - 2026-12-14

### Documentation

- `docs/VERIFICATION.md` now records the GitHub Actions results (every run on `main` finished with `success`). The earlier local verification sections are unchanged.

## 0.1.1 - 2026-12-14

### Fixed

- The README limitations no longer say the GitHub Actions workflow was never run; it has run (ruff, migrations check, pytest).

## 0.1.0 - 2026-12-13
- First release: agents with tool and collection allowlists, tool registry with JSON Schema validation (http_get, doc_search, calculator, MCP client over stdio), pgvector RAG with local fastembed embeddings and citations, tool-calling loop with step and time limits, Anthropic and Ollama provider adapters, workflows with retries, exponential backoff, timeouts and resume, human approval for tools and steps, execution logs, evals with metrics, JWT roles (admin, operator, approver, viewer), dashboard, Docker Compose, Alembic migration, JSON logging.
- Product name: Verbatix Agentic AI Platform (package `verbatix-agentic-platform`).
- Verified: 65 tests pass against PostgreSQL 16 with pgvector; clean `docker compose down -v && up --build`; migrations up and down; real retry backoff (2.01 s, 4.01 s); approval by API and by UI; RAG on pgvector inside the container; real MCP server round trip; hard-kill recovery and workflow resume; the Ollama adapter against a live Ollama with `qwen2.5:3b`, `qwen2.5:1.5b` and `llama3.2:1b` (calculator and `http_get` tool calls, denials caused by real models for a domain and a collection, a multi-agent workflow with a human approval step). See docs/VERIFICATION.md.
- Verified with limits: RAG with a real model works only in some runs of `qwen2.5:3b`; `llama3.2:1b` does not do usable tool calling; citations appear in tool output but rarely in the final answer.
- Not verified: the Anthropic adapter against the live API (no key); a call outside the tool allowlist caused by a real model (not observed; covered by tests); MCP against a third-party reference server; the GitHub Actions workflow.
