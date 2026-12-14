"""Tool registry and the built-in tools: http_get, doc_search, calculator. MCP tools are stored in the tools table by discovery."""

import ast
import math
import operator
from urllib.parse import urlparse

import httpx
import jsonschema
from sqlalchemy.orm import Session

from app import mcp_client, rag
from app.config import get_settings
from app.models import Agent, AuditLog, McpServer, Tool


class ToolDenied(Exception):
    """The agent is not permitted to do this (tool, collection or domain)."""


class ToolError(Exception):
    """The tool ran and failed, or its arguments were invalid."""


BUILTIN = {
    "http_get": {
        "description": "HTTP GET of a URL. Only domains on the server allowlist are reachable; large responses are rejected.",
        "input_schema": {"type": "object", "properties": {"url": {"type": "string", "maxLength": 2000}}, "required": ["url"], "additionalProperties": False},
    },
    "doc_search": {
        "description": "Semantic search in the document collections this agent may read. Returns chunks with document_id and chunk_id for citation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 1000},
                "collection": {"type": "string", "maxLength": 80},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    "calculator": {
        "description": "Evaluate an arithmetic expression (+ - * / // % **, parentheses, sqrt, abs, round, min, max).",
        "input_schema": {"type": "object", "properties": {"expression": {"type": "string", "minLength": 1, "maxLength": 200}}, "required": ["expression"], "additionalProperties": False},
    },
}


def sync_builtins(db: Session) -> None:
    for name, spec in BUILTIN.items():
        t = db.get(Tool, name)
        if t is None:
            db.add(Tool(name=name, kind="builtin", requires_approval=False, **spec))
        else:  # keep the admin's requires_approval choice
            t.description, t.input_schema = spec["description"], spec["input_schema"]
    db.commit()


# ---- calculator -------------------------------------------------------------------------------------------------
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max}


def _eval(n: ast.AST):
    if isinstance(n, ast.Constant) and type(n.value) in (int, float):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
        a, b = _eval(n.left), _eval(n.right)
        if isinstance(n.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e6):
            raise ToolError("exponent too large")
        return _BIN[type(n.op)](a, b)
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub | ast.UAdd):
        return -_eval(n.operand) if isinstance(n.op, ast.USub) else _eval(n.operand)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
        return _FUNCS[n.func.id](*[_eval(a) for a in n.args])
    raise ToolError("unsupported expression")


def calculator(expression: str) -> str:
    try:
        return str(_eval(ast.parse(expression, mode="eval").body))
    except (SyntaxError, ZeroDivisionError, OverflowError, ValueError, TypeError, RecursionError) as e:
        raise ToolError(f"cannot evaluate: {e}") from e


# ---- http_get ---------------------------------------------------------------------------------------------------
def http_get(url: str) -> str:
    s = get_settings()
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("only absolute http(s) URLs are supported")
    host = u.hostname.lower()
    if not any(host == d or host.endswith("." + d) for d in s.http_domains):
        raise ToolDenied(f"domain '{host}' is not in HTTP_GET_ALLOWED_DOMAINS")
    try:
        with httpx.Client(timeout=s.http_get_timeout, follow_redirects=False) as c, c.stream("GET", url) as r:
            if r.is_redirect:
                raise ToolError(f"redirect to {r.headers.get('location')} not followed")
            body = b""
            for part in r.iter_bytes():
                body += part
                if len(body) > s.http_get_max_bytes:
                    raise ToolError(f"response larger than {s.http_get_max_bytes} bytes")
            return f"HTTP {r.status_code}\n" + body.decode("utf-8", "replace")
    except httpx.HTTPError as e:
        raise ToolError(f"request failed: {e}") from e


# ---- dispatch ---------------------------------------------------------------------------------------------------
def visible_tools(db: Session, agent: Agent) -> list[dict]:
    rows = [db.get(Tool, n) for n in agent.allowed_tools]
    return [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in rows if t]


def execute(db: Session, agent: Agent, name: str, args: dict) -> str:
    """Enforce the agent's allowlists, validate args against the tool's JSON Schema, run the tool. Raises ToolDenied / ToolError."""
    tool = db.get(Tool, name) if name in agent.allowed_tools else None
    if tool is None:
        raise ToolDenied(f"tool '{name}' is not in this agent's allowlist")
    try:
        jsonschema.validate(args, tool.input_schema)
    except jsonschema.ValidationError as e:
        raise ToolError(f"invalid arguments: {e.message}") from e
    if tool.kind == "mcp":
        server = db.get(McpServer, tool.mcp_server_id)
        try:
            return mcp_client.call_tool(server, tool.remote_name, args)
        except mcp_client.McpError as e:
            raise ToolError(str(e)) from e
    if name == "calculator":
        return calculator(args["expression"])
    if name == "http_get":
        return http_get(args["url"])
    if name == "doc_search":
        allowed = list(agent.allowed_collections)
        if (c := args.get("collection")) is not None:
            if c in allowed:
                allowed = [c]
            elif len(allowed) == 1:
                # One granted collection: a model often fills this optional argument with an invented name. The search stays inside the grant, and the audit log records the request.
                db.add(AuditLog(user_id=None, action="doc_search_collection_ignored", target=f"agent:{agent.id}", detail={"requested": c, "searched": allowed[0]}))
            else:
                raise ToolDenied(f"collection '{c}' is not readable by this agent")
        if not allowed:
            raise ToolDenied("this agent has no readable collections")
        hits = rag.search(db, allowed, args["query"], args.get("top_k", 4))
        import json

        return json.dumps(hits, ensure_ascii=False)
    raise ToolError(f"no implementation for tool '{name}'")
