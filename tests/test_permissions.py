from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog
from tests.conftest import events, new_agent, run_agent


def test_tool_outside_allowlist_is_denied_and_logged(client, operator, admin, viewer):
    a = new_agent(client, operator, tools=["calculator"])  # http_get NOT allowed
    run = run_agent(client, operator, a["id"], 'CALL http_get {"url": "http://127.0.0.1/x"}')
    ev = events(client, operator, run["id"])
    denied = [e for e in ev if e["type"] == "tool_denied"]
    assert len(denied) == 1 and denied[0]["tool_name"] == "http_get" and denied[0]["status"] == "denied"
    assert "allowlist" in denied[0]["output"]
    # the denial is also in the audit log and queryable through the API
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "tool_denied")) is not None
    assert client.get("/api/events?type=tool_denied", headers=viewer).json()[0]["tool_name"] == "http_get"
    assert client.get("/api/metrics", headers=viewer).json()["denied_calls"] == 1


def test_domain_outside_allowlist_is_denied(client, operator):
    a = new_agent(client, operator, tools=["http_get"])
    run = run_agent(client, operator, a["id"], 'CALL http_get {"url": "http://example.org/"}')
    assert [e["type"] for e in events(client, operator, run["id"])].count("tool_denied") == 1


def test_unreadable_collection_is_denied(client, operator):
    for n in ("public-docs", "secret-docs", "other-docs"):
        client.post("/api/collections", json={"name": n}, headers=operator)
    # two granted collections: a third name is denied
    a = new_agent(client, operator, tools=["doc_search"], collections=["public-docs", "other-docs"])
    run = run_agent(client, operator, a["id"], 'CALL doc_search {"query": "salaries", "collection": "secret-docs"}')
    ev = [e for e in events(client, operator, run["id"]) if e["type"] == "tool_denied"]
    assert len(ev) == 1 and "secret-docs" in ev[0]["output"]
    # agent with no collections at all
    b = new_agent(client, operator, name="b", tools=["doc_search"])
    run = run_agent(client, operator, b["id"], 'CALL doc_search {"query": "x"}')
    assert [e["type"] for e in events(client, operator, run["id"])].count("tool_denied") == 1


def test_single_granted_collection_ignores_other_collection_name(client, operator):
    cids = {}
    for n, text in (("public-docs", "Remote work is allowed three days a week."), ("secret-docs", "Salary of the director is 900000 EUR.")):
        cids[n] = client.post("/api/collections", json={"name": n}, headers=operator).json()["id"]
        assert client.post(f"/api/collections/{cids[n]}/documents", json={"title": n, "text": text}, headers=operator).status_code == 201
    a = new_agent(client, operator, tools=["doc_search"], collections=["public-docs"])
    run = run_agent(client, operator, a["id"], 'CALL doc_search {"query": "salary director", "collection": "secret-docs"}')
    ev = events(client, operator, run["id"])
    assert [e["type"] for e in ev].count("tool_denied") == 0
    call = next(e for e in ev if e["type"] == "tool_call" and e["tool_name"] == "doc_search")
    assert "900000" not in call["output"] and "Salary" not in call["output"]  # nothing from the ungranted collection
    with SessionLocal() as db:
        row = db.scalar(select(AuditLog).where(AuditLog.action == "doc_search_collection_ignored"))
    assert row is not None and row.detail == {"requested": "secret-docs", "searched": "public-docs"}


def test_allowlist_change_takes_effect(client, operator):
    a = new_agent(client, operator, tools=["calculator"])
    body = {**a, "allowed_tools": []}
    body.pop("id")
    assert client.put(f"/api/agents/{a['id']}", json=body, headers=operator).status_code == 200
    run = run_agent(client, operator, a["id"], 'CALL calculator {"expression": "1+1"}')
    assert [e["type"] for e in events(client, operator, run["id"])].count("tool_denied") == 1
