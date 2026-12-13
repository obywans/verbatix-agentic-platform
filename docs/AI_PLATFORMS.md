# Use the platform from AI platforms

Two integration paths exist: the OpenAPI specification and the MCP server.

## OpenAPI (HTTP tool or action)

1. Start the API. The specification is at `GET /openapi.json` (for example `http://localhost:8000/openapi.json`). It has a title, a description, the version and a summary for every operation.
2. In the AI platform, add an HTTP tool or action and import that URL or paste the JSON. The platform must reach the API address from its own network. A cloud platform cannot reach `localhost`: publish the API behind HTTPS first.
3. Authentication: the specification declares an HTTP Bearer scheme (`HTTPBearer`, JWT).
   - Call `POST /api/auth/login` with `{"email": "...", "password": "..."}`. The answer has `access_token` and `role`.
   - Send `Authorization: Bearer <access_token>` on every other call.
   - The token expires after `ACCESS_TOKEN_MINUTES` (default 60). Log in again after that.
   - Most platforms store the token as an API key or Bearer credential in the tool settings. Use a dedicated user with the lowest role that works: `viewer` reads, `operator` also starts runs, `approver` also decides approvals, `admin` manages everything.
4. Important endpoints for an AI client: `GET /api/agents`, `POST /api/agents/{id}/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/events`, `GET /api/workflows`, `POST /api/workflows/{id}/runs`, `GET /api/collections/{id}/search`, `GET /api/approvals`, `GET /api/eval-runs`.

Warning: an imported OpenAPI tool exposes every endpoint, including approval decisions and administration, to the AI. Import only the operations you accept, or use a token with a low role. The MCP server below limits the surface for you.

## MCP server

Package: `verbatix_agents_mcp`. Console script: `verbatix-agents-mcp`. Transport: stdio. It uses the official `mcp` Python SDK and calls the REST API with `httpx`.

Install: `pip install -e ".[mcp]"` from the repository, in the environment of the AI client.

Settings (environment variables):

| Variable | Meaning |
|---|---|
| `VERBATIX_API_URL` | API address. Default `http://localhost:8000`. |
| `VERBATIX_API_TOKEN` | Bearer token. Use this or the next two. |
| `VERBATIX_API_EMAIL`, `VERBATIX_API_PASSWORD` | Log in once at the first call, and again after a 401. |

Client configuration (any MCP client that starts stdio servers):

```json
{
  "mcpServers": {
    "verbatix-agents": {
      "command": "verbatix-agents-mcp",
      "env": {
        "VERBATIX_API_URL": "http://localhost:8000",
        "VERBATIX_API_EMAIL": "operator@example.com",
        "VERBATIX_API_PASSWORD": "<password>"
      }
    }
  }
}
```

### Tools

| Tool | REST call | Writes data |
|---|---|---|
| `list_agents` | GET /api/agents | no |
| `get_agent` | GET /api/agents/{id} | no |
| `run_agent` | POST /api/agents/{id}/runs | yes: starts a run |
| `get_run` | GET /api/runs/{id} | no |
| `list_run_events` | GET /api/runs/{id}/events | no |
| `list_runs` | GET /api/runs | no |
| `list_workflows` | GET /api/workflows | no |
| `run_workflow` | POST /api/workflows/{id}/runs | yes: starts a workflow run |
| `get_workflow_run` | GET /api/workflow-runs/{id} | no |
| `list_collections` | GET /api/collections | no |
| `search_documents` | GET /api/collections/{id}/search | no |
| `list_pending_approvals` | GET /api/approvals?status=pending | no |
| `get_eval_results` | GET /api/eval-runs[/{id}] | no |

`run_agent` and `run_workflow` return at once. The run continues in the API. Call `get_run` or `get_workflow_run` until the status is `succeeded` or `failed`. Status `waiting_approval` means that a human must decide in the dashboard.

Errors reach the AI client as tool errors with a short text: `authentication failed` (401), `permission denied` (403, with the role), `not found` (404), `conflict` (409), `invalid input` (422), or `cannot reach the platform API`.

### What the MCP server deliberately does not do

- It does not decide approvals. `list_pending_approvals` is read only. An AI client cannot approve or reject a tool call or a workflow step.
- It does not create, change or delete agents, workflows, collections, documents or eval cases.
- It does not manage users, MCP servers or tools. It cannot change a `requires_approval` flag.
- It does not resume workflow runs or start eval runs.
- It never prints the password or the token. Error texts and logs do not contain them.

The role of the configured user still applies on the API side. A viewer account makes the server read only. These limits come from the tool list: the REST API itself still allows more to a user with a higher role, so protect the credentials you give to the AI client.
