# Changelog

Versioning follows Semantic Versioning. Each release lists what changed and what was verified.

## 0.3.2 - 2026-12-30

### Changed
- The Docker image is rebuilt with the current dependencies, among them FastAPI 0.170.4, MCP SDK 2.4.1 and psycopg 3.3.11. The application code does not change, except for the version number.

### Known issue
- `pip-audit` reports CVE-2026-137940 in Pillow 13.0.0, which FastEmbed installs. The fault is in Pillow's ImageMath module, which neither this project nor FastEmbed uses. On 2026-12-30 there is no fixed version of Pillow.

## 0.3.1 - 2026-12-22

### Fixed
- The API and the MCP package report the release version. Version 0.3.0 reported 0.2.5.

### Changed
- The Docker actions use their current major versions. Pull requests that change the image now build it without publishing.
- The README drops outdated limitations.

## 0.3.0 - 2026-12-22

### Changed
- CI workflows updated to actions/checkout v7, actions/setup-python v7 and actions/cache v6.

### Added
- Workflow that rebuilds the project page from the README (always builds from the default branch; release events use the tag).
- README "In plain words" section (English).

### Fixed
- Pages generator line lengths.

## 0.2.5 - 2026-12-15

### Changed

- The version numbers now agree with `pyproject.toml`. The OpenAPI document said 0.2.2 and `verbatix_agents_mcp.__version__` said 0.2.0. Both now say 0.2.5. The test in `tests/test_mcp_server.py` checks the new value.
- No other change. The code, the dependencies and the CI workflows do not change.

## 0.2.4 - 2026-12-14

### Changed

- CI: macOS 15 on arm64 moved from the push workflow to a weekly workflow (`.github/workflows/macos-arm-weekly.yml`, Mondays 06:00 UTC, also started by hand). GitHub cancelled the arm64 job on push for lack of runners, so runs showed as failed without a code error. macOS 15 on Intel stays in the push workflow.
- CI: macOS 26 on arm64 is no longer in the matrix. GitHub often had no free macOS arm64 runner and cancelled the job, so runs showed as failed without a code error. macOS 26 on arm64 passed on 2026-12-14 (see `docs/VERIFICATION.md`). macOS 15 on arm64 and macOS 15 on Intel stay in CI.

## 0.2.3 - 2026-12-14

### Changed

- CI: the smoke test now runs on Ubuntu 22.04, 24.04 and 26.04, Ubuntu 24.04 on arm64, Windows Server 2022 and 2025, macOS 15 and 26 on arm64, and macOS 15 on Intel. Before, it ran on one Ubuntu, one Windows and one macOS version.
- CI: the full test suite on PostgreSQL now runs on Ubuntu 24.04 on x86_64 and on arm64.
- CI: each job has a time limit (20 minutes for the smoke test, 30 minutes for the full test suite).
- Windows 11 on arm64 is not in CI. `psycopg[binary]` has no wheel for Windows on arm64, so the install fails.

### Verified

See `docs/VERIFICATION.md`, section "CI on more operating systems (2026-12-14)".

## 0.2.2 - 2026-12-14

### Changed

- `doc_search`: when an agent has exactly one granted collection and the model passes a different `collection` name, the search runs in the granted collection instead of denying the call. The audit log records the request as `doc_search_collection_ignored`. With two or more granted collections, a name outside the grant is still denied. No collection outside the grant is ever searched.

### Verified

See `docs/VERIFICATION.md`, section "doc_search collection argument (2026-12-14)".

## 0.2.1 - 2026-12-14

### Documentation

- README lists which platforms were verified and which were not.

## 0.2.0 - 2026-12-14

### Added

- MCP server (`verbatix_agents_mcp`, console script `verbatix-agents-mcp`, optional extra `[mcp]`): stdio transport, 13 tools, thin client of the REST API. It does not expose approval decisions or administration.
- Workflow `publish-image.yml`: multi-architecture image (`linux/amd64`, `linux/arm64`) to `ghcr.io/obywans/verbatix-agentic-platform` on version tags.
- `docker-compose.image.yml`: the same stack with the published image.
- CI job `portability`: install, ruff and an import and OpenAPI smoke test on Ubuntu, Windows and macOS.
- `docs/AI_PLATFORMS.md`, README sections "Run on Windows, macOS and Linux" and "AI platforms", `scripts/verify_mcp.py`.
- 15 tests for the MCP server (in-memory MCP client against the real app and PostgreSQL).

### Changed

- OpenAPI: description and `bearerFormat: JWT` on the Bearer scheme.
- The MCP client allowlist check accepts Windows paths and `.exe` names.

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
