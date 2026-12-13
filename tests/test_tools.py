import pytest

from app.tools import ToolDenied, ToolError, calculator, http_get
from tests.conftest import events, new_agent, run_agent


@pytest.mark.parametrize("expr,out", [("1+2*3", "7"), ("(1+2)*3", "9"), ("sqrt(16)+2**3", "12.0"), ("10//3", "3"), ("-4+abs(-2)", "-2"), ("max(1,5,3)", "5")])
def test_calculator_ok(expr, out):
    assert calculator(expr) == out


@pytest.mark.parametrize("expr", ["__import__('os').system('id')", "open('/etc/passwd')", "1/0", "9**9**9", "a+1", "1;2", "lambda: 1", "(1).__class__", "'a'*10"])
def test_calculator_rejects_unsafe_or_invalid(expr):
    with pytest.raises(ToolError):
        calculator(expr)


def test_http_get_allowlist_size_redirect(http_server):
    assert "hello from the local test server" in http_get(f"{http_server}/hello")
    with pytest.raises(ToolError, match="larger than"):
        http_get(f"{http_server}/big")
    with pytest.raises(ToolError, match="redirect"):
        http_get(f"{http_server}/redirect")
    with pytest.raises(ToolDenied):
        http_get("http://example.org/")
    with pytest.raises(ToolDenied):
        http_get("http://127.0.0.1.evil.com/")  # suffix tricks must not pass
    with pytest.raises(ToolError):
        http_get("file:///etc/passwd")


def test_tool_runs_through_agent_and_is_logged(client, operator, http_server):
    a = new_agent(client, operator, tools=["calculator", "http_get"])
    run = run_agent(client, operator, a["id"], f'CALL calculator {{"expression": "6*7"}}\nCALL http_get {{"url": "{http_server}/hello"}}')
    assert run["status"] == "succeeded" and "42" in run["output"] and "hello from the local test server" in run["output"]
    ev = events(client, operator, run["id"])
    assert [e["type"] for e in ev] == ["llm_call", "tool_call", "tool_call", "llm_call"]
    assert all(e["latency_ms"] is not None for e in ev) and ev[1]["tool_name"] == "calculator" and ev[1]["input"] and ev[1]["output"] == "42"
    assert run["tokens_in"] > 0


def test_invalid_arguments_rejected_by_json_schema(client, operator):
    a = new_agent(client, operator)
    run = run_agent(client, operator, a["id"], 'CALL calculator {"expr": "1+1"}')
    ev = [e for e in events(client, operator, run["id"]) if e["type"] == "tool_call"][0]
    assert ev["status"] == "error" and "invalid arguments" in ev["output"]


def test_large_output_is_truncated_in_log(client, operator, http_server, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "http_get_max_bytes", 400_000)
    a = new_agent(client, operator, tools=["http_get"])
    run = run_agent(client, operator, a["id"], f'CALL http_get {{"url": "{http_server}/big"}}')
    out = [e for e in events(client, operator, run["id"]) if e["type"] == "tool_call"][0]["output"]
    assert "truncated" in out and len(out) < 2200
