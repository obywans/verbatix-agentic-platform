"""Real check of the MCP server over stdio against a running stack.

Env: VERBATIX_API_URL, VERBATIX_API_EMAIL, VERBATIX_API_PASSWORD (an admin or operator).
Needs ENABLE_TEST_PROVIDER=true on the API: the agent uses the deterministic test provider, not a language model.
Run: python scripts/verify_mcp.py"""

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

URL = os.environ["VERBATIX_API_URL"]
EMAIL, PASSWORD = os.environ["VERBATIX_API_EMAIL"], os.environ["VERBATIX_API_PASSWORD"]


def setup_agent() -> None:
    """The MCP server cannot create agents on purpose, so the check creates one through the REST API."""
    token = httpx.post(f"{URL}/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
    body = {"name": "mcp-check", "instructions": "Be useful.", "provider": "test", "model": "scripted", "allowed_tools": ["calculator"], "allowed_collections": []}
    r = httpx.post(f"{URL}/api/agents", json=body, headers={"Authorization": f"Bearer {token}"})
    print("REST setup: create agent ->", r.status_code)


async def main() -> None:
    exe = shutil.which("verbatix-agents-mcp") or str(Path(sys.executable).with_name("verbatix-agents-mcp"))
    params = StdioServerParameters(command=exe, env={"VERBATIX_API_URL": URL, "VERBATIX_API_EMAIL": EMAIL, "VERBATIX_API_PASSWORD": PASSWORD})
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        print("initialize ->", init.server_info.name, "protocol", init.protocol_version)
        tools = (await s.list_tools()).tools
        print("list_tools ->", len(tools), "tools:", ", ".join(sorted(t.name for t in tools)))

        async def call(name: str, **args):
            res = await s.call_tool(name, args)
            text = "".join(c.text for c in res.content if c.type == "text")
            print(f"call_tool {name}({json.dumps(args)}) -> is_error={res.is_error}", text[:300].replace("\n", " "))
            return json.loads(text) if not res.is_error else text

        agents = await call("list_agents")
        run = await call("run_agent", agent_id=agents[0]["id"], input='CALL calculator {"expression": "6*7"}')
        for _ in range(30):
            done = await call("get_run", run_id=run["id"])
            if done["status"] != "running":
                break
            time.sleep(0.5)
        assert done["status"] == "succeeded" and done["output"] == "RESULT: 42", done
        await call("list_run_events", run_id=run["id"])
        await call("list_pending_approvals")
        await call("get_run", run_id=999999)  # not found: must come back as an error result
        print("OK")


setup_agent()
asyncio.run(main())
