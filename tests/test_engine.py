import time

import httpx

from app.llm import AnthropicProvider, OllamaProvider
from tests.conftest import events, new_agent, run_agent


def test_max_steps_stops_a_looping_agent(client, operator):
    a = new_agent(client, operator, max_steps=3)
    run = run_agent(client, operator, a["id"], "LOOP")
    assert run["status"] == "failed" and "max_steps (3) exceeded" in run["error"] and run["steps_taken"] == 3


def test_time_limit_marks_run_timed_out(client, operator):
    a = new_agent(client, operator, timeout_seconds=1)
    run = run_agent(client, operator, a["id"], "SLEEP 1.3\nCALL calculator {\"expression\": \"1+1\"}")
    assert run["status"] == "timed_out" and "time limit" in run["error"]


def test_provider_failure_marks_run_failed_with_error_event(client, operator):
    a = new_agent(client, operator)
    run = run_agent(client, operator, a["id"], "RAISE")
    assert run["status"] == "failed" and "provider error" in run["error"]
    assert events(client, operator, run["id"])[-1]["type"] == "error"


def test_unconfigured_real_providers_fail_cleanly(client, operator):
    a = new_agent(client, operator, name="anth", provider="anthropic", model="some-model")
    run = run_agent(client, operator, a["id"], "hello")
    assert run["status"] == "failed" and "ANTHROPIC_API_KEY" in run["error"]
    b = new_agent(client, operator, name="oll", provider="ollama", model="none")
    run = run_agent(client, operator, b["id"], "hello")
    assert run["status"] == "failed" and "ollama request failed" in run["error"]  # nothing listens on localhost:11434 in CI


def test_test_provider_can_be_disabled(client, operator, monkeypatch):
    from app.config import get_settings

    a = new_agent(client, operator)
    monkeypatch.setattr(get_settings(), "enable_test_provider", False)
    run = run_agent(client, operator, a["id"], "hi")
    assert run["status"] == "failed" and "disabled" in run["error"]


# ---- adapter protocol tests: a fake HTTP server speaking each wire format (NOT the real services) -------------------
def test_anthropic_adapter_wire_format():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"], seen["headers"] = req.read(), req.headers
        return httpx.Response(200, json={"content": [{"type": "text", "text": "plan"}, {"type": "tool_use", "id": "tu_1", "name": "calculator", "input": {"expression": "2+2"}}], "usage": {"input_tokens": 11, "output_tokens": 7}})

    p = AnthropicProvider("sk-test", "https://api.anthropic.com", transport=httpx.MockTransport(handler))
    msgs = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "name": "calculator", "arguments": {"expression": "1"}}, {"id": "b", "name": "calculator", "arguments": {"expression": "2"}}]},
        {"role": "tool", "tool_call_id": "a", "name": "calculator", "content": "1"},
        {"role": "tool", "tool_call_id": "b", "name": "calculator", "content": "2"},
    ]
    r = p.chat("m", "sys", msgs, [{"name": "calculator", "description": "d", "input_schema": {"type": "object"}}], 5)
    assert (r.text, r.tool_calls, r.tokens_in, r.tokens_out) == ("plan", [{"id": "tu_1", "name": "calculator", "arguments": {"expression": "2+2"}}], 11, 7)
    import json

    body = json.loads(seen["body"])
    assert seen["headers"]["x-api-key"] == "sk-test" and body["tools"][0]["input_schema"] == {"type": "object"}
    assert body["messages"][2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "1"}, {"type": "tool_result", "tool_use_id": "b", "content": "2"}]}


def test_ollama_adapter_wire_format():
    def handler(req: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(req.read())
        assert body["stream"] is False and body["messages"][0]["role"] == "system" and body["tools"][0]["function"]["name"] == "calculator"
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "3*3"}}}]}, "prompt_eval_count": 20, "eval_count": 4})

    p = OllamaProvider("http://localhost:11434", transport=httpx.MockTransport(handler))
    r = p.chat("m", "sys", [{"role": "user", "content": "q"}], [{"name": "calculator", "description": "d", "input_schema": {"type": "object"}}], 5)
    assert r.tool_calls == [{"id": "call_0", "name": "calculator", "arguments": {"expression": "3*3"}}] and (r.tokens_in, r.tokens_out) == (20, 4)


def test_provider_http_error_becomes_provider_error():
    import pytest

    from app.llm import ProviderError

    p = AnthropicProvider("k", "https://x", transport=httpx.MockTransport(lambda r: httpx.Response(529, text="overloaded")))
    with pytest.raises(ProviderError, match="529"):
        p.chat("m", "s", [{"role": "user", "content": "q"}], [], 5)


def test_restart_recovery_marks_running_runs_failed(client, operator):
    from app import engine
    from app.db import SessionLocal
    from app.models import Agent, Run

    a = new_agent(client, operator)
    with SessionLocal() as db:
        r = Run(agent_id=a["id"], input="x", status="running")
        db.add(r)
        db.commit()
        rid = r.id
        assert db.get(Agent, a["id"])
    assert engine.recover_interrupted() == 1
    got = client.get(f"/api/runs/{rid}", headers=operator).json()
    assert got["status"] == "failed" and "restart" in got["error"]
    time.sleep(0)
