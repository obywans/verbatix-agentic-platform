# Verbatix Agentic AI Platform

A backend and light web UI for running enterprise agents under explicit permissions. An agent can call only the tools on its allowlist and read only the document collections it was granted. Every denied attempt is logged. Risky tools and workflow steps pause until a human with the approver role decides. Every run keeps a detailed execution log, and per-agent evaluation suites report success rate, latency and token usage on a dashboard.

Nothing is simulated in the product code path: tools make real HTTP requests, run real arithmetic, query a real pgvector index and talk to real MCP servers over stdio. The only stand-in is a deterministic *test provider* that replaces the language model in automated tests and demos. It is off by default and labelled as such.

![Dashboard](docs/screenshots/01-dashboard-pending-approvals.png)

## In plain words

**What it does:** A control room for AI assistants that do work for a company. Each assistant can use only the tools you allow and read only the documents you give it. Risky actions wait until a person approves them. The system records every step, and tests measure how well each assistant works.

**For whom:** Companies that use AI assistants.

**Can I use it?** No. It is a server program for professionals. Look at the pictures to see how it works.

**En palabras sencillas (español):** Una sala de control para asistentes de IA que trabajan para una empresa. Cada asistente solo puede usar las herramientas que tú permites y solo puede leer los documentos que tú le das. Las acciones con riesgo esperan hasta que una persona las aprueba. El sistema registra cada paso, y unas pruebas miden cómo trabaja cada asistente.

**Para quién:** Empresas que usan asistentes de IA.

**¿Puedo usarlo?** No. Es un programa de servidor para profesionales. Mira las imágenes para ver cómo funciona.

New to these words? A short glossary (repository, open source, plugin, Docker and more) is on https://obywans.github.io/

¿No conoces estas palabras? Hay un glosario corto (repositorio, código abierto, plugin, Docker y más) en https://obywans.github.io/

## Architecture

```mermaid
flowchart LR
    UI[Browser UI<br/>HTML + vanilla JS] -->|JWT bearer| API
    subgraph API[FastAPI app]
      AUTH[Auth + roles<br/>admin / operator / approver / viewer]
      ROUTES[REST routers]
      ENGINE[Engine: tool-calling loop,<br/>approvals, timeouts, workflows]
      TOOLS[Tool registry<br/>JSON Schema validation + allowlists]
    end
    ROUTES --> ENGINE --> TOOLS
    ENGINE -->|SQLAlchemy 2| PG[(PostgreSQL 16 + pgvector)]
    TOOLS -->|doc_search| PG
    TOOLS -->|allowlisted domains| WEB[(HTTP GET)]
    TOOLS -->|stdio| MCP[MCP servers]
    TOOLS -->|fastembed, local CPU| EMB[Embedding model]
    ENGINE -->|provider interface| LLM[(Anthropic API / Ollama)]
    MIG[Alembic migrations] --> PG
```

## Concepts

- **Agent**: name, instructions, provider, model, `allowed_tools`, `allowed_collections`, `max_steps`, `timeout_seconds`.
- **Permissions**: the tool allowlist is enforced twice, when the tool list is offered to the model and again when a call arrives (a model can hallucinate a tool name). `doc_search` can only read the agent's collections. If an agent has exactly one collection and the model passes another name, the search runs in the granted collection and the audit log records the request as `doc_search_collection_ignored`. If an agent has two or more collections, a name outside the grant is denied. `http_get` can only reach domains in `HTTP_GET_ALLOWED_DOMAINS`. A denied call is returned to the model as `ERROR: denied: ...`, recorded as a `tool_denied` event and written to the audit log.
- **Tools**: each tool has a JSON Schema. Arguments are validated before the tool runs. Built in: `http_get` (domain allowlist, size cap, no redirects), `doc_search` (pgvector RAG with citations), `calculator` (AST-based, no `eval`). MCP tools are discovered from a configured server and named `<server>__<tool>`. Each tool has a `requires_approval` flag; discovered MCP tools start with it set to true.
- **Runs**: the model plans, calls tools in a loop and answers. State (messages, step count, tokens, active time) lives in PostgreSQL, so a run paused for approval resumes later on any worker.
- **Approvals**: when a call hits a `requires_approval` tool the run moves to `waiting_approval` and an approval record is created. A user with the approver or admin role accepts or rejects. Rejection ends the run (`rejected`). Both decisions are audited.
- **Workflows**: steps with `depends_on`, one agent per step, prompt templates (`{{input}}`, `{{steps.<key>.output}}`), per-step `max_retries`, `backoff_seconds`, `backoff_factor`, `timeout_seconds` and `requires_approval`. Steps run in dependency order. Every attempt is its own run row with timestamps. A failed workflow can be resumed: succeeded steps are kept, the failed step gets a new retry budget.
- **Evals**: per-agent cases with checkable criteria (`contains`, `not_contains`, `regex`, `tool_used`, `tool_not_used`, `max_steps`). A case also needs the run to succeed. Results give success rate, average latency and token totals.

### Roles

| Role | Can do |
|---|---|
| viewer | read everything (agents, runs, logs, approvals, metrics) |
| operator | viewer + create/update agents, collections, documents, workflows; start runs, workflows, evals; resume workflows |
| approver | viewer + decide approvals |
| admin | everything, plus users, MCP servers, tool `requires_approval` flags, agent deletion |

Errors: 401 missing or invalid token, 403 role not allowed, 404 unknown object, 409 conflict (duplicate name, approval already decided, workflow not resumable), 422 invalid input.

## Run with Docker Compose

```bash
cp .env.example .env    # set POSTGRES_PASSWORD, SECRET_KEY, BOOTSTRAP_ADMIN_* to real values
docker compose up -d --build --wait
curl http://localhost:8000/health
```

The image bakes in the embedding model, so the container needs no network access for RAG. Open http://localhost:8000/ for the dashboard and http://localhost:8000/docs for the OpenAPI documentation. The first admin is created at start-up when `BOOTSTRAP_ADMIN_EMAIL` and a 12+ character `BOOTSTRAP_ADMIN_PASSWORD` are set and the users table is empty.

## Run locally

Needs Python 3.12 and PostgreSQL 16 with pgvector (`pgvector/pgvector:pg16`).

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e ".[dev]"
cp .env.example .env    # edit values
alembic upgrade head
uvicorn app.main:app --reload
```

## Run on Windows, macOS and Linux

The platform runs in Docker on every desktop system. Install Docker Desktop (Windows, macOS) or Docker Engine (Linux). The image supports `linux/amd64` and `linux/arm64`, so it runs on Intel, AMD and Apple Silicon machines.

Use the published image (no build step):

```bash
# Linux, macOS, Git Bash
git clone https://github.com/obywans/verbatix-agentic-platform.git && cd verbatix-agentic-platform
cp .env.example .env    # set POSTGRES_PASSWORD, SECRET_KEY, BOOTSTRAP_ADMIN_* to real values
docker compose -f docker-compose.image.yml up -d --wait
curl http://localhost:8000/health
```

```powershell
# Windows PowerShell
git clone https://github.com/obywans/verbatix-agentic-platform.git; cd verbatix-agentic-platform
Copy-Item .env.example .env    # set POSTGRES_PASSWORD, SECRET_KEY, BOOTSTRAP_ADMIN_* to real values
docker compose -f docker-compose.image.yml up -d --wait
Invoke-RestMethod http://localhost:8000/health
```

To build the image yourself, use `docker compose up -d --build --wait` as shown above. The published image appears after the owner pushes a release tag.

Run from source (needs Python 3.12 and PostgreSQL 16 with pgvector):

```bash
# Linux, macOS
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

```powershell
# Windows PowerShell
py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Then copy `.env.example` to `.env`, edit the values, run `alembic upgrade head` and `uvicorn app.main:app`. The CI workflow installs the package and runs lint and an import check on Ubuntu (22.04, 24.04, 26.04, and 24.04 on arm64), Windows Server (2022, 2025) and macOS 15 on Intel. A separate workflow (`.github/workflows/macos-arm-weekly.yml`) runs the same check on macOS 15 on arm64 once a week. The full test suite runs on Ubuntu 24.04 only (x86_64 and arm64).

### Verified platforms

Checked on 2026-12-14 for version 0.2.4. The CI results come from GitHub Actions on every push.

| Platform | What was checked | Result |
|---|---|---|
| Ubuntu 24.04 on x86_64 and on arm64 (GitHub Actions) | Install, ruff, import and OpenAPI check, full test suite on PostgreSQL | Pass |
| Ubuntu 22.04 and 26.04 (GitHub Actions) | Install, ruff, import and OpenAPI check, no database | Pass |
| Windows Server 2022 and 2025 (GitHub Actions) | Install, ruff, import and OpenAPI check, no database | Pass |
| macOS 15 and 26 on arm64, macOS 15 on Intel (GitHub Actions; macOS 15 on arm64 runs weekly, macOS 26 was checked on 2026-12-14 only) | Install, ruff, import and OpenAPI check, no database | Pass |
| macOS arm64 (local) | Full test suite, Docker Compose stack, MCP server over stdio | Pass |
| Docker image, linux/amd64 and linux/arm64 | Built and published to ghcr.io by CI. The manifest was read without a login. | Pass |
| Docker image, linux/amd64, run on an x86_64 Ubuntu 26.04 host | Pulled from ghcr.io and started with docker-compose.image.yml: health, OpenAPI version, login, wrong password, protected route with and without token, MCP SDK import | Pass |
| Windows 11 Pro (native, Intel N100 mini PC, no Docker) | Python 3.12.10: install, ruff, import and OpenAPI check, no database | Pass |

Not verified:

- Windows 11 on arm64. `psycopg[binary]` has no wheel for Windows on arm64, so the install fails. It is not in CI.
- Docker Desktop on Windows. The mini PC used for the native check has virtualization disabled in its firmware.
- A native run of the application and of the full test suite on Windows. They need PostgreSQL with pgvector, and this check did not install a Windows build of it.
- The full test suite on the Windows and macOS runners of GitHub Actions.
- The MCP server with any client other than the official MCP SDK client.

## AI platforms

Two ways connect an AI platform to the API.

**MCP server (stdio).** The package `verbatix_agents_mcp` is a thin client of the REST API. Install it next to the API source and set the API address and credentials in the client configuration:

```bash
pip install -e ".[mcp]"    # adds the console script verbatix-agents-mcp
```

```json
{
  "mcpServers": {
    "verbatix-agents": {
      "command": "verbatix-agents-mcp",
      "args": [],
      "env": {
        "VERBATIX_API_URL": "http://localhost:8000",
        "VERBATIX_API_EMAIL": "operator@example.com",
        "VERBATIX_API_PASSWORD": "<password>"
      }
    }
  }
}
```

Use `VERBATIX_API_TOKEN` (a Bearer token from `POST /api/auth/login`) instead of email and password if you prefer. Use the full path to the script if it is not on the `PATH` of the client (Windows: `.venv\Scripts\verbatix-agents-mcp.exe`). The role of that user limits every tool: a viewer cannot start runs. Create a dedicated user for the AI client.

Tools: `list_agents`, `get_agent`, `run_agent`, `get_run`, `list_run_events`, `list_runs`, `list_workflows`, `run_workflow`, `get_workflow_run`, `list_collections`, `search_documents`, `list_pending_approvals`, `get_eval_results`.

**OpenAPI.** The API serves its specification at `/openapi.json`. Any platform that imports OpenAPI actions or HTTP tools can use it. See [docs/AI_PLATFORMS.md](docs/AI_PLATFORMS.md).

## Providers

| Provider | Value | Notes |
|---|---|---|
| Anthropic API | `anthropic` | needs `ANTHROPIC_API_KEY`; the agent's `model` is passed through unchanged |
| Ollama | `ollama` | `OLLAMA_BASE_URL` (from a container: `http://host.docker.internal:11434`, already set in `.env.example`); use a model that supports tool calling; see Known limitations for what was observed |
| Test provider | `test` | deterministic, NOT a language model; needs `ENABLE_TEST_PROVIDER=true`; for tests and demos only |

Embeddings use fastembed (`BAAI/bge-small-en-v1.5`, 384 dimensions, local CPU, no key). To plug in another embedding provider implement `embed(texts) -> list[list[float]]` in `app/embeddings.py`; the pgvector column is fixed at 384 dimensions, so another dimension needs a migration and a re-index.

## Example

```bash
TOKEN=$(curl -s localhost:8000/api/auth/login -H 'content-type: application/json' \
  -d '{"email":"admin@example.com","password":"..."}' | jq -r .access_token)
curl -s localhost:8000/api/agents -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' -d '{
  "name": "analyst", "instructions": "Answer from the handbook and cite chunks.",
  "provider": "ollama", "model": "<a tool-capable model you pulled>",
  "allowed_tools": ["doc_search", "calculator"], "allowed_collections": ["handbook"],
  "max_steps": 6, "timeout_seconds": 120 }'
curl -s localhost:8000/api/agents/1/runs -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"input": "How many remote days are allowed per week?"}'   # 202, then poll GET /api/runs/1 and /api/runs/1/events
```

## MCP

`POST /api/mcp-servers` (admin) registers a stdio server (`command` must be in `MCP_ALLOWED_COMMANDS`). `POST /api/mcp-servers/{id}/discover` starts it, lists its tools and stores them with their JSON Schemas. The repo ships a minimal server (`python -m app.mcp_demo_server`, tools `word_count` and `reverse`) used by the tests and the compose verification. The client uses the official `mcp` Python SDK and starts one server process per call.

## Tests

```bash
docker run -d --name opa-testdb -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=opa_test -p 5434:5432 pgvector/pgvector:pg16
export DATABASE_URL=postgresql+psycopg://test:test@localhost:5434/opa_test SECRET_KEY=$(openssl rand -hex 32)
ruff check . && pytest -q
```

Tests run against real PostgreSQL with pgvector (schema built by the Alembic migration), the real fastembed model (downloaded on first run) and real MCP stdio subprocesses. The first run downloads about 70 MB. See [docs/VERIFICATION.md](docs/VERIFICATION.md) for what was run and what the output was.

## Security notes

- Passwords use bcrypt, tokens are HS256 JWTs. The role is read from the database on every request.
- An admin who registers an MCP stdio server chooses a command that runs as the API user (for example `python -c ...`). Keep `MCP_ALLOWED_COMMANDS` tight and give the admin role to few people. Third-party MCP tools default to `requires_approval=true`.
- `http_get` has no private-address filter beyond the domain allowlist. Do not allowlist a domain that resolves to an internal address.
- The MCP server cannot decide approvals, create or delete agents, manage users or MCP servers, or change tool flags. An AI client can start runs and read data only. Human approval steps stay with humans in the UI or the REST API. The server never prints the password or token. Details: [docs/AI_PLATFORMS.md](docs/AI_PLATFORMS.md).
- All UI output is written with `textContent`, so agent and tool output cannot inject markup.

## Known limitations

- **Small local models are unreliable with the tool loop.** The Ollama adapter was verified against a live Ollama (0.40.22) with `qwen2.5:3b`, `qwen2.5:1.5b` and `llama3.2:1b`, through all four scenarios (RAG with `doc_search`, `http_get` and `calculator`, a denied call, a workflow with an approval step). Calculator and `http_get` calls worked on both Qwen models; RAG worked in some runs of `qwen2.5:3b` only (it often invents the optional `collection` argument; since 0.2.2 the platform ignores that argument when the agent has one collection, and still denies it when the agent has several); `llama3.2:1b` writes tool calls as text and the platform sees no call. A run is `succeeded` even when the model's answer is wrong or empty. Models do not reliably copy citations into the final answer; the tool output always carries them. Figures and raw output: docs/VERIFICATION.md, section "End-to-end with a local model".
- The Anthropic adapter was **not** run against the live API (no key); it is tested only against a fake HTTP server that follows the wire format.
- A call to a tool outside an agent's allowlist, caused by a real model, was **not** observed: the models only used the tools they were offered. That denial is covered by tests and the deterministic test provider; real models did cause denials for a domain outside the allowlist and a collection outside the grant.
- MCP was verified against the server in this repo, using the real protocol through the official SDK. It was not run against a third-party reference server.
- MCP transport is stdio only. There is no connection pooling.
- The MCP server of this repo (`verbatix_agents_mcp`) has no hosted endpoint: it runs on the machine of the AI client and needs network access to the API. It was tested only with the official Python SDK client, not with a specific AI product. A client that starts a run cannot approve it: runs with approval gates stay in `waiting_approval` until a human decides.
- The multi-architecture image workflow and the Windows and macOS CI jobs were written but not run before the release. The image was built and run on arm64 only.
- Execution uses an in-process thread pool: single API instance only. A hard crash marks in-flight runs and workflows as failed (`interrupted by server restart`); workflows can then be resumed. A graceful stop waits for in-flight work.
- The time limit is checked between steps and after each model reply. A tool call already in progress is bounded only by its own timeout (`http_get`, MCP).
- Token usage is counted, not priced. The test provider reports word counts, not tokens.
- No separation of duties: an approver who also started a run can approve it.
- Authorization is per collection, not per document. Tokens cannot be revoked before they expire.
- The UI is minimal: it monitors, approves and starts runs. Agents, workflows and eval cases are managed through the API.
- The GitHub Actions workflow (ruff, migrations check, pytest) has run on GitHub after the first push. `docs/VERIFICATION.md` records the state before that push.

## Contact

Author: Hudisteanu Marius

obywans@gmail.com
