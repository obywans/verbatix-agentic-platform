from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog
from tests.conftest import events, new_agent, run_agent


def _setup(client, admin, operator, tool="calculator"):
    client.patch(f"/api/tools/{tool}", json={"requires_approval": True}, headers=admin)
    return new_agent(client, operator, tools=["calculator"])


def test_tool_with_requires_approval_pauses_until_approved(client, admin, operator, approver, viewer):
    a = _setup(client, admin, operator)
    run = run_agent(client, operator, a["id"], 'CALL calculator {"expression": "20+22"}')
    assert run["status"] == "waiting_approval" and run["output"] is None
    pend = client.get("/api/approvals?status=pending", headers=viewer).json()
    assert len(pend) == 1 and pend[0]["tool_name"] == "calculator" and pend[0]["arguments"] == {"expression": "20+22"}
    assert [e["type"] for e in events(client, operator, run["id"])] == ["llm_call", "approval_requested"]  # tool NOT executed yet
    # operator and viewer cannot decide
    for h in (operator, viewer):
        assert client.post(f"/api/approvals/{pend[0]['id']}/decision", json={"approve": True}, headers=h).status_code == 403
    r = client.post(f"/api/approvals/{pend[0]['id']}/decision", json={"approve": True, "comment": "ok"}, headers=approver)
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["decided_by"]
    done = client.get(f"/api/runs/{run['id']}", headers=operator).json()
    assert done["status"] == "succeeded" and done["output"] == "RESULT: 42"
    assert [e["type"] for e in events(client, operator, run["id"])] == ["llm_call", "approval_requested", "approval_decision", "tool_call", "llm_call"]
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "approval_approved")).detail["comment"] == "ok"
    # a second decision is a conflict
    assert client.post(f"/api/approvals/{pend[0]['id']}/decision", json={"approve": False}, headers=approver).status_code == 409


def test_rejection_stops_the_run_and_tool_never_runs(client, admin, operator, approver):
    a = _setup(client, admin, operator)
    run = run_agent(client, operator, a["id"], 'CALL calculator {"expression": "1+1"}')
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    assert client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": False, "comment": "no"}, headers=approver).json()["status"] == "rejected"
    done = client.get(f"/api/runs/{run['id']}", headers=operator).json()
    assert done["status"] == "rejected" and "rejected" in done["error"]
    assert "tool_call" not in [e["type"] for e in events(client, operator, run["id"])]
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "approval_rejected")) is not None


def test_multiple_calls_resume_after_the_gated_one(client, admin, operator, approver):
    client.patch("/api/tools/calculator", json={"requires_approval": True}, headers=admin)
    a = new_agent(client, operator, tools=["calculator", "http_get"])
    run = run_agent(client, operator, a["id"], 'CALL http_get {"url": "http://example.org"}\nCALL calculator {"expression": "2*8"}')
    assert run["status"] == "waiting_approval"  # http_get was denied first (domain), then the calculator call paused
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": True}, headers=approver)
    done = client.get(f"/api/runs/{run['id']}", headers=operator).json()
    assert done["status"] == "succeeded" and "16" in done["output"]


def test_decision_on_missing_approval_is_404(client, approver):
    assert client.post("/api/approvals/42/decision", json={"approve": True}, headers=approver).status_code == 404
