import json

import pytest

from app import mcp_client
from app.models import McpServer
from tests.conftest import events, new_agent, run_agent

DEMO = {"name": "demo", "command": "python", "args": ["-m", "app.mcp_demo_server"]}


def test_client_lists_and_calls_real_stdio_server():
    srv = McpServer(name="demo", command="python", args=["-m", "app.mcp_demo_server"])
    names = {t["name"] for t in mcp_client.list_tools(srv)}
    assert names == {"word_count", "reverse"}
    assert mcp_client.call_tool(srv, "word_count", {"text": "one two three"}) == "3"
    assert mcp_client.call_tool(srv, "reverse", {"text": "abc"}) == "cba"
    with pytest.raises(mcp_client.McpError):
        mcp_client.call_tool(srv, "no_such_tool", {})


def test_command_allowlist_and_missing_command(client, admin):
    r = client.post("/api/mcp-servers", json={"name": "evil", "command": "rm", "args": ["-rf", "/"]}, headers=admin)
    assert r.status_code == 422 and "MCP_ALLOWED_COMMANDS" in r.text
    r = client.post("/api/mcp-servers", json={"name": "ghost", "command": "python3", "args": []}, headers=admin)
    assert r.status_code == 201


def test_discover_register_and_agent_invocation_with_approval(client, admin, operator, approver):
    sid = client.post("/api/mcp-servers", json=DEMO, headers=admin).json()["id"]
    assert client.post("/api/mcp-servers", json=DEMO, headers=admin).status_code == 409
    assert client.post(f"/api/mcp-servers/{sid}/discover", headers=operator).status_code == 403
    tools = client.post(f"/api/mcp-servers/{sid}/discover", headers=admin).json()
    assert {t["name"] for t in tools} == {"demo__word_count", "demo__reverse"}
    assert all(t["requires_approval"] for t in tools)  # safe default for third-party tools
    wc = next(t for t in tools if t["name"] == "demo__word_count")
    assert wc["input_schema"]["properties"]["text"]["type"] == "string"
    client.patch("/api/tools/demo__word_count", json={"requires_approval": False}, headers=admin)
    a = new_agent(client, operator, tools=["demo__word_count"])
    run = run_agent(client, operator, a["id"], 'CALL demo__word_count {"text": "a b c d e"}')
    assert run["status"] == "succeeded" and run["output"] == "RESULT: 5"
    # bad args are rejected by the discovered JSON schema before the server is called
    run = run_agent(client, operator, a["id"], 'CALL demo__word_count {"text": 5}')
    assert "invalid arguments" in json.dumps(events(client, operator, run["id"]))
    # an MCP tool left at requires_approval=true pauses the run
    new = client.post("/api/agents", json={**{k: a[k] for k in ("instructions", "provider", "model", "max_steps", "timeout_seconds")}, "name": "g", "allowed_tools": ["demo__reverse"], "allowed_collections": []}, headers=operator).json()
    run = run_agent(client, operator, new["id"], 'CALL demo__reverse {"text": "abc"}')
    assert run["status"] == "waiting_approval"
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": True}, headers=approver)
    assert client.get(f"/api/runs/{run['id']}", headers=operator).json()["output"] == "RESULT: cba"


def test_unreachable_server_is_a_tool_error_not_a_crash(client, admin, operator):
    sid = client.post("/api/mcp-servers", json={"name": "bad", "command": "python", "args": ["-c", "import sys; sys.exit(3)"]}, headers=admin).json()["id"]
    assert client.post(f"/api/mcp-servers/{sid}/discover", headers=admin).status_code == 502
