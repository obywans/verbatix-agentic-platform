"""Minimal real MCP client over stdio (official `mcp` SDK). Each call starts the configured server process, performs the
initialize handshake, runs one request and shuts the process down. No connection pooling: simple and isolated, at the cost of start-up latency."""

import asyncio
import shutil

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.config import get_settings
from app.models import McpServer


class McpError(Exception):
    pass


def check_command(command: str) -> None:
    name = command.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".exe")
    if name not in get_settings().mcp_commands:
        raise McpError(f"command '{name}' is not in MCP_ALLOWED_COMMANDS")
    if shutil.which(command) is None:
        raise McpError(f"command '{command}' not found on PATH")


async def _with_session(server: McpServer, fn, timeout: float):
    check_command(server.command)
    params = StdioServerParameters(command=server.command, args=list(server.args))
    try:
        with anyio.fail_after(timeout):
            async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                return await fn(s)
    except TimeoutError as e:
        raise McpError(f"MCP server '{server.name}' timed out after {timeout}s") from e
    except McpError:
        raise
    except Exception as e:  # noqa: BLE001 - surface any transport/protocol failure as one error type
        raise McpError(f"MCP server '{server.name}' failed: {e}") from e


def list_tools(server: McpServer, timeout: float | None = None) -> list[dict]:
    async def fn(s):
        return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in (await s.list_tools()).tools]

    return asyncio.run(_with_session(server, fn, timeout or get_settings().mcp_call_timeout))


def call_tool(server: McpServer, tool: str, arguments: dict, timeout: float | None = None) -> str:
    async def fn(s):
        res = await s.call_tool(tool, arguments)
        text = "\n".join(c.text for c in res.content if getattr(c, "type", "") == "text")
        if res.is_error:
            raise McpError(f"MCP tool error: {text}")
        return text

    return asyncio.run(_with_session(server, fn, timeout or get_settings().mcp_call_timeout))
