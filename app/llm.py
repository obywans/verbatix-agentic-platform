"""LLM provider interface and adapters.

Neutral message format used everywhere (stored in runs.messages):
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments"}]}
  {"role": "tool", "tool_call_id", "name", "content": str}
"""

import json
import re
import threading
import time
from dataclasses import dataclass, field

import httpx

from app.config import get_settings


class ProviderError(Exception):
    pass


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, base_url: str, transport: httpx.BaseTransport | None = None):
        self.api_key, self.base_url, self.transport = api_key, base_url.rstrip("/"), transport

    @staticmethod
    def to_wire(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in m.get("tool_calls", [])
                ]
                out.append({"role": "assistant", "content": blocks})
            else:  # consecutive tool results must share one user message
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
        return out

    def chat(self, model, system, messages, tools, timeout) -> LLMResponse:
        body = {"model": model, "max_tokens": 2048, "system": system, "messages": self.to_wire(messages)}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in tools]
        try:
            with httpx.Client(transport=self.transport, timeout=timeout) as c:
                r = c.post(f"{self.base_url}/v1/messages", json=body, headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"})
        except httpx.HTTPError as e:
            raise ProviderError(f"anthropic request failed: {e}") from e
        if r.status_code != 200:
            raise ProviderError(f"anthropic HTTP {r.status_code}: {r.text[:300]}")
        d = r.json()
        text = "".join(b["text"] for b in d["content"] if b["type"] == "text")
        calls = [{"id": b["id"], "name": b["name"], "arguments": b["input"]} for b in d["content"] if b["type"] == "tool_use"]
        u = d.get("usage", {})
        return LLMResponse(text, calls, u.get("input_tokens", 0), u.get("output_tokens", 0))


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None):
        self.base_url, self.transport = base_url.rstrip("/"), transport

    @staticmethod
    def to_wire(system: str, messages: list[dict]) -> list[dict]:
        out = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                out.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in m["tool_calls"]]})
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_name": m["name"], "content": m["content"]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def chat(self, model, system, messages, tools, timeout) -> LLMResponse:
        body = {"model": model, "stream": False, "messages": self.to_wire(system, messages)}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
        try:
            with httpx.Client(transport=self.transport, timeout=timeout) as c:
                r = c.post(f"{self.base_url}/api/chat", json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"ollama request failed: {e}") from e
        if r.status_code != 200:
            raise ProviderError(f"ollama HTTP {r.status_code}: {r.text[:300]}")
        d = r.json()
        msg = d["message"]
        calls = [
            {"id": f"call_{i}", "name": c["function"]["name"], "arguments": c["function"].get("arguments") or {}}
            for i, c in enumerate(msg.get("tool_calls") or [])
        ]
        return LLMResponse(msg.get("content") or "", calls, d.get("prompt_eval_count", 0), d.get("eval_count", 0))


_flaky: dict[str, int] = {}
_flaky_lock = threading.Lock()


class ScriptedProvider:
    """DETERMINISTIC TEST PROVIDER. Not a language model. It parses directives in the first user message:

      CALL <tool> <json-args>   request this tool call on the first turn
      SAY <text>                final answer text
      SLEEP <seconds>           sleep before answering
      RAISE                     always raise a provider error
      FLAKY <key> <n>           raise for the first n calls with this key (process-wide counter)
      LOOP                      keep requesting a calculator call forever (to hit max_steps)

    After tool results arrive it answers "RESULT: <tool outputs joined by ' | '>" (or the SAY text). Token counts are word counts.
    Only available when ENABLE_TEST_PROVIDER=true.
    """

    name = "test"

    def chat(self, model, system, messages, tools, timeout) -> LLMResponse:
        first = messages[0]["content"]
        words = len(first.split())
        for line in first.splitlines():
            if m := re.match(r"FLAKY (\S+) (\d+)$", line.strip()):
                with _flaky_lock:
                    _flaky[m[1]] = _flaky.get(m[1], 0) + 1
                    n = _flaky[m[1]]
                if n <= int(m[2]):
                    raise ProviderError(f"flaky failure {n}/{m[2]}")
            if line.strip() == "RAISE":
                raise ProviderError("scripted failure")
            if m := re.match(r"SLEEP (\S+)$", line.strip()):
                time.sleep(float(m[1]))
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        if "LOOP" in first.split():
            return LLMResponse("looping", [{"id": f"c{len(messages)}", "name": "calculator", "arguments": {"expression": "1+1"}}], words, 1)
        calls = []
        for i, line in enumerate(first.splitlines()):
            if m := re.match(r"CALL (\S+)\s*(.*)$", line.strip()):
                calls.append({"id": f"call_{i}", "name": m[1], "arguments": json.loads(m[2] or "{}")})
        if calls and not tool_msgs:
            return LLMResponse("Plan: call the requested tools, then report.", calls, words, 5)
        say = next((line.strip()[4:] for line in first.splitlines() if line.strip().startswith("SAY ")), None)
        if tool_msgs:
            return LLMResponse("RESULT: " + " | ".join(m["content"] for m in tool_msgs), [], words, 5)
        return LLMResponse(say or "OK", [], words, 2)


def get_provider(name: str):
    s = get_settings()
    if name == "anthropic":
        if not s.anthropic_api_key:
            raise ProviderError("ANTHROPIC_API_KEY is not configured")
        return AnthropicProvider(s.anthropic_api_key, s.anthropic_base_url)
    if name == "ollama":
        return OllamaProvider(s.ollama_base_url)
    if name == "test":
        if not s.enable_test_provider:
            raise ProviderError("the test provider is disabled (set ENABLE_TEST_PROVIDER=true in test environments only)")
        return ScriptedProvider()
    raise ProviderError(f"unknown provider: {name}")
