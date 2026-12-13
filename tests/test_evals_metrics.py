from tests.conftest import new_agent, run_agent


def test_eval_run_computes_metrics_and_criteria(client, operator, viewer):
    a = new_agent(client, operator, tools=["calculator"])
    cases = [
        {"name": "adds", "input": 'CALL calculator {"expression": "2+3"}', "criteria": [{"type": "contains", "value": "5"}, {"type": "tool_used", "value": "calculator"}, {"type": "max_steps", "value": 2}]},
        {"name": "regex", "input": 'CALL calculator {"expression": "10*10"}', "criteria": [{"type": "regex", "value": r"RESULT: \d{3}"}]},
        {"name": "wrong on purpose", "input": 'CALL calculator {"expression": "1+1"}', "criteria": [{"type": "contains", "value": "999"}]},
        {"name": "tool must not be used", "input": "SAY hello", "criteria": [{"type": "tool_not_used", "value": "calculator"}, {"type": "not_contains", "value": "error"}]},
    ]
    for c in cases:
        assert client.post(f"/api/agents/{a['id']}/eval-cases", json=c, headers=operator).status_code == 201
    r = client.post(f"/api/agents/{a['id']}/evals/run", headers=operator)
    assert r.status_code == 202
    er = client.get(f"/api/eval-runs/{r.json()['id']}", headers=viewer).json()
    assert er["status"] == "done" and er["total"] == 4 and er["passed"] == 3 and er["success_rate"] == 0.75
    assert er["total_tokens"] > 0 and er["avg_latency_ms"] is not None
    failed = [x for x in er["results"] if not x["passed"]]
    assert len(failed) == 1 and any(d["criterion"] == "contains: 999" and not d["passed"] for d in failed[0]["details"])
    m = client.get("/api/metrics", headers=viewer).json()
    assert m["latest_evals"][0]["success_rate"] == 0.75 and m["runs_by_status"]["succeeded"] == 4 and m["runs_total"] == 4
    assert {"tool": "calculator", "status": "ok", "count": 3} in m["tool_calls"]


def test_eval_validation_and_empty(client, operator):
    a = new_agent(client, operator)
    assert client.post(f"/api/agents/{a['id']}/evals/run", headers=operator).status_code == 409
    for crit in ([{"type": "nope", "value": "x"}], [{"type": "regex", "value": "("}], [{"type": "contains"}], [{"type": "max_steps", "value": 0}], []):
        r = client.post(f"/api/agents/{a['id']}/eval-cases", json={"name": "c", "input": "i", "criteria": crit}, headers=operator)
        assert r.status_code == 422, crit
    assert client.post("/api/agents/99/eval-cases", json={"name": "c", "input": "i", "criteria": [{"type": "contains", "value": "x"}]}, headers=operator).status_code == 404
    assert client.get("/api/eval-runs/99", headers=operator).status_code == 404


def test_metrics_reflect_runs_and_pending_approvals(client, admin, operator, viewer):
    a = new_agent(client, operator)
    run_agent(client, operator, a["id"], 'CALL calculator {"expression": "1+1"}')
    run_agent(client, operator, a["id"], "RAISE")
    client.patch("/api/tools/calculator", json={"requires_approval": True}, headers=admin)
    run_agent(client, operator, a["id"], 'CALL calculator {"expression": "1+1"}')
    m = client.get("/api/metrics", headers=viewer).json()
    assert m["runs_by_status"] == {"succeeded": 1, "failed": 1, "waiting_approval": 1} and m["pending_approvals"] == 1
    assert m["tokens_in"] > 0 and m["avg_run_latency_ms"] is not None
