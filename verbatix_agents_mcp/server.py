"""MCP tools over the platform REST API.

Deliberately NOT exposed: deciding approvals, creating or deleting agents, user and MCP-server administration,
tool flags such as requires_approval. Those stay with humans in the UI or the REST API."""

import json
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from verbatix_agents_mcp.client import ApiClient

Id = Annotated[int, Field(ge=1)]


def build_server(api: ApiClient | None = None) -> MCPServer:
    api = api or ApiClient.from_env()
    mcp = MCPServer("verbatix-agents")

    async def _req(method: str, path: str, **kw: Any) -> str:
        # One JSON text block per call: a bare list return would be split into one content block per item.
        return json.dumps(await api.request(method, path, **kw), ensure_ascii=False)

    @mcp.tool()
    async def list_agents() -> str:
        """List all agents with their provider, model, allowed tools and allowed collections."""
        return await _req("GET", "/api/agents")

    @mcp.tool()
    async def get_agent(agent_id: Id) -> str:
        """Get one agent by id."""
        return await _req("GET", f"/api/agents/{agent_id}")

    @mcp.tool()
    async def run_agent(agent_id: Id, input: Annotated[str, Field(min_length=1, max_length=20000)]) -> str:
        """Start a run of an agent with a text input. Returns the run (with its id) at once; the run executes in the background.
        Poll get_run until status is succeeded or failed. Status waiting_approval means a human must approve a tool call in the platform. Needs the operator or admin role."""
        return await _req("POST", f"/api/agents/{agent_id}/runs", json={"input": input})

    @mcp.tool()
    async def get_run(run_id: Id) -> str:
        """Get a run: status, output, error, steps and token counts."""
        return await _req("GET", f"/api/runs/{run_id}")

    @mcp.tool()
    async def list_run_events(run_id: Id) -> str:
        """List the execution log of a run in order: model calls, tool calls, denials, approvals."""
        return await _req("GET", f"/api/runs/{run_id}/events")

    @mcp.tool()
    async def list_runs(
        status: Annotated[str | None, Field(description="Filter: running, waiting_approval, succeeded or failed")] = None,
        agent_id: Annotated[int | None, Field(ge=1)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> str:
        """List recent runs, newest first."""
        return await _req("GET", "/api/runs", params={k: v for k, v in {"status": status, "agent_id": agent_id, "limit": limit}.items() if v is not None})

    @mcp.tool()
    async def list_workflows() -> str:
        """List workflows and their steps."""
        return await _req("GET", "/api/workflows")

    @mcp.tool()
    async def run_workflow(workflow_id: Id, input: Annotated[str, Field(min_length=1, max_length=20000)]) -> str:
        """Start a workflow run with a text input. Returns the workflow run at once. Poll get_workflow_run. Approval steps still need a human. Needs the operator or admin role."""
        return await _req("POST", f"/api/workflows/{workflow_id}/runs", json={"input": input})

    @mcp.tool()
    async def get_workflow_run(workflow_run_id: Id) -> str:
        """Get a workflow run with the state of each step."""
        return await _req("GET", f"/api/workflow-runs/{workflow_run_id}")

    @mcp.tool()
    async def list_collections() -> str:
        """List document collections (knowledge bases)."""
        return await _req("GET", "/api/collections")

    @mcp.tool()
    async def search_documents(
        collection_id: Id,
        query: Annotated[str, Field(min_length=1, max_length=1000)],
        k: Annotated[int, Field(ge=1, le=10)] = 4,
    ) -> str:
        """Semantic search in one collection. Returns the best k chunks with source titles and scores."""
        return await _req("GET", f"/api/collections/{collection_id}/search", params={"q": query, "k": k})

    @mcp.tool()
    async def list_pending_approvals() -> str:
        """List approval requests that wait for a human decision. Read only: this server cannot approve or reject."""
        return await _req("GET", "/api/approvals", params={"status": "pending"})

    @mcp.tool()
    async def get_eval_results(eval_run_id: Annotated[int | None, Field(ge=1, description="Omit to list the latest eval runs")] = None) -> str:
        """Get the results of one eval run (per case pass or fail), or list the latest eval runs when no id is given."""
        return await _req("GET", f"/api/eval-runs/{eval_run_id}" if eval_run_id else "/api/eval-runs")

    return mcp


def main() -> None:
    build_server().run()  # stdio; nothing is printed to stdout except protocol messages
