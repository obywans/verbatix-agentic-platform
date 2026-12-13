"""The MCP server against the real FastAPI app (ASGI transport) and the real PostgreSQL test database, through an in-memory MCP client."""

import asyncio
import json

import httpx
from mcp.client import Client

from app.main import app
from tests.conftest import make_user, new_agent
from verbatix_agents_mcp.client import ApiClient
from verbatix_agents_mcp.server import build_server

EXPECTED = {
    "list_agents", "get_agent", "run_agent", "get_run", "list_run_events", "list_runs", "list_workflows", "run_workflow",
    "get_workflow_run", "list_collections", "search_documents", "list_pending_approvals", "get_eval_results",
}  # fmt: skip


def token_of(headers: dict) -> str:
    return headers["Authorization"].split()[1]


def mcp_run(token: str, steps, **creds):
    """Run steps(call) inside an MCP session. call(name, **args) returns (is_error, parsed JSON or error text)."""

    async def go():
        api = ApiClient("http://test", token=token, transport=httpx.ASGITransport(app=app), **creds)
        async with Client(build_server(api)) as c:

            async def call(name, **args):
                r = await c.call_tool(name, args)
                text = "".join(x.text for x in r.content if x.type == "text")
                return r.is_error, (text if r.is_error else json.loads(text))

            return await steps(call, c)

    return asyncio.run(go())


def test_tool_list_has_no_approval_or_admin_tools(client, admin):
    async def steps(call, c):
        return {t.name for t in (await c.list_tools()).tools}

    names = mcp_run(token_of(admin), steps)
    assert names == EXPECTED
    assert not [n for n in names if any(w in n for w in ("decide", "approve", "reject", "delete", "create", "user", "mcp_server", "requires"))]


def test_read_and_run_tools(client, admin, operator, viewer):
    a = new_agent(client, admin, tools=("calculator",))

    async def steps(call, c):
        assert await call("list_agents") == (False, [a])
        assert (await call("get_agent", agent_id=a["id"]))[1]["name"] == "a1"
        err, run = await call("run_agent", agent_id=a["id"], input='CALL calculator {"expression": "2+3"}')
        assert not err and run["agent_id"] == a["id"]
        err, done = await call("get_run", run_id=run["id"])
        assert done["status"] == "succeeded"
        err, ev = await call("list_run_events", run_id=run["id"])
        assert any(e["type"] == "tool_call" for e in ev)
        err, runs = await call("list_runs", status="succeeded", agent_id=a["id"], limit=5)
        assert [r["id"] for r in runs] == [run["id"]]
        return True

    assert mcp_run(token_of(operator), steps)


def test_workflow_tools(client, admin, operator):
    a = new_agent(client, admin, tools=())
    r = client.post("/api/workflows", json={"name": "wf", "steps": [{"key": "s1", "agent": a["name"], "prompt": "SAY {{input}}"}]}, headers=admin)
    assert r.status_code == 201, r.text

    async def steps(call, c):
        err, wfs = await call("list_workflows")
        assert [w["name"] for w in wfs] == ["wf"]
        err, wr = await call("run_workflow", workflow_id=wfs[0]["id"], input="hello")
        assert not err
        err, detail = await call("get_workflow_run", workflow_run_id=wr["id"])
        assert detail["status"] == "succeeded" and detail["steps"][0]["status"] == "succeeded"
        return True

    assert mcp_run(token_of(operator), steps)


def test_collections_and_search(client, admin, viewer):
    cid = client.post("/api/collections", json={"name": "docs"}, headers=admin).json()["id"]
    client.post(f"/api/collections/{cid}/documents", json={"title": "Pets", "text": "Cats sleep a lot. Dogs bark at strangers."}, headers=admin)

    async def steps(call, c):
        err, cols = await call("list_collections")
        assert [x["name"] for x in cols] == ["docs"]
        err, hits = await call("search_documents", collection_id=cid, query="dogs bark", k=2)
        assert not err and hits and "Dogs" in json.dumps(hits)
        return True

    assert mcp_run(token_of(viewer), steps)


def test_pending_approvals_is_read_only_and_eval_results(client, admin, operator):
    a = new_agent(client, admin, tools=("calculator",))
    client.post(f"/api/agents/{a['id']}/eval-cases", json={"name": "c1", "input": "SAY hi", "criteria": [{"type": "contains", "value": "hi"}]}, headers=admin)
    er = client.post(f"/api/agents/{a['id']}/evals/run", headers=admin)
    assert er.status_code == 202, er.text

    async def steps(call, c):
        assert await call("list_pending_approvals") == (False, [])
        err, runs = await call("get_eval_results")
        assert [r["id"] for r in runs] == [er.json()["id"]]
        err, detail = await call("get_eval_results", eval_run_id=er.json()["id"])
        assert not err and "results" in detail
        return True

    assert mcp_run(token_of(operator), steps)


def test_pending_approval_visible_but_not_decidable(client, admin, operator):
    client.patch("/api/tools/calculator", json={"requires_approval": True}, headers=admin)
    a = new_agent(client, admin, tools=("calculator",))
    r = client.post(f"/api/agents/{a['id']}/runs", json={"input": 'CALL calculator {"expression": "1+1"}'}, headers=admin)
    assert r.status_code == 202

    async def steps(call, c):
        err, pend = await call("list_pending_approvals")
        assert not err and len(pend) == 1 and pend[0]["status"] == "pending"
        return pend[0]["id"]

    aid = mcp_run(token_of(operator), steps)
    assert client.get("/api/approvals", params={"status": "pending"}, headers=admin).json()[0]["id"] == aid  # untouched


def test_auth_failure_bad_token(client):
    async def steps(call, c):
        return await call("list_agents")

    err, msg = mcp_run("not-a-token", steps)
    assert err and "authentication failed" in msg


def test_no_credentials(client):
    async def steps(call, c):
        return await call("list_agents")

    err, msg = mcp_run("", steps)
    assert err and "not authenticated" in msg


def test_login_with_email_and_password_and_wrong_password(client):
    make_user("viewer", "v@example.com")

    async def steps(call, c):
        return await call("list_agents")

    assert mcp_run("", steps, email="v@example.com", password="correct-horse-battery") == (False, [])
    err, msg = mcp_run("", steps, email="v@example.com", password="wrong-password-123")
    assert err and "login failed" in msg and "wrong-password-123" not in msg


def test_relogin_after_token_rejected(client):
    make_user("viewer", "v@example.com")

    async def steps(call, c):
        return await call("list_agents")

    assert mcp_run("expired-token", steps, email="v@example.com", password="correct-horse-battery") == (False, [])


def test_permission_failure_403(client, admin, viewer):
    a = new_agent(client, admin)

    async def steps(call, c):
        return await call("run_agent", agent_id=a["id"], input="x")

    err, msg = mcp_run(token_of(viewer), steps)
    assert err and "permission denied" in msg and "viewer" in msg


def test_not_found_and_invalid_input(client, viewer):
    async def steps(call, c):
        return [await call("get_run", run_id=999), await call("get_agent", agent_id=999), await call("search_documents", collection_id=999, query="x")]

    for err, msg in mcp_run(token_of(viewer), steps):
        assert err and "not found" in msg


def test_input_schema_rejects_bad_arguments(client, viewer):
    async def steps(call, c):
        return await call("get_run", run_id=0)

    err, _ = mcp_run(token_of(viewer), steps)
    assert err


def test_unreachable_api():
    async def go():
        api = ApiClient("http://127.0.0.1:1", token="t", timeout=2)
        async with Client(build_server(api)) as c:
            r = await c.call_tool("list_agents", {})
            return r.is_error, r.content[0].text

    err, msg = asyncio.run(go())
    assert err and "cannot reach the platform API" in msg


def test_openapi_served_with_bearer_scheme(client):
    o = client.get("/openapi.json").json()
    assert o["info"]["title"] and o["info"]["description"] and o["info"]["version"] == "0.2.0"
    assert o["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert all(op.get("summary") for p in o["paths"].values() for op in p.values())
