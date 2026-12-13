from sqlalchemy import select

from app.db import SessionLocal
from app.models import Run
from tests.conftest import new_agent

DEF = lambda steps, name="wf": {"name": name, "steps": steps}  # noqa: E731


def _wf(client, headers, steps, name="wf"):
    r = client.post("/api/workflows", json=DEF(steps, name), headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _start(client, headers, wid, text="start"):
    r = client.post(f"/api/workflows/{wid}/runs", json={"input": text}, headers=headers)
    assert r.status_code == 202, r.text
    return client.get(f"/api/workflow-runs/{r.json()['id']}", headers=headers).json()


def test_sequential_steps_pass_outputs_and_persist_state(client, operator):
    new_agent(client, operator, name="calc")
    new_agent(client, operator, name="echo", tools=[])
    wf = _wf(client, operator, [
        {"key": "s1", "agent": "calc", "prompt": 'CALL calculator {"expression": "{{input}}"}'},
        {"key": "s2", "agent": "echo", "prompt": "SAY got: {{steps.s1.output}}", "depends_on": ["s1"]},
    ])
    wr = _start(client, operator, wf["id"], "6*7")
    assert wr["status"] == "succeeded" and [s["status"] for s in wr["steps"]] == ["succeeded", "succeeded"]
    assert wr["steps"][0]["output"] == "RESULT: 42" and wr["steps"][1]["output"] == "got: RESULT: 42"
    with SessionLocal() as db:
        prompts = [r.input for r in db.scalars(select(Run).order_by(Run.id))]
    assert "RESULT: 42" in prompts[1]  # step 2 really received step 1's output


def test_definition_validation(client, operator):
    new_agent(client, operator, name="calc")
    bad = [
        [{"key": "a", "agent": "calc", "prompt": "x", "depends_on": ["b"]}, {"key": "b", "agent": "calc", "prompt": "x"}],  # forward dependency
        [{"key": "a", "agent": "calc", "prompt": "x"}, {"key": "a", "agent": "calc", "prompt": "x"}],  # duplicate key
        [{"key": "a", "agent": "calc", "prompt": "{{steps.z.output}}"}],  # reference without dependency
        [{"key": "a", "agent": "ghost", "prompt": "x"}],  # unknown agent -> 422 from the router
        [{"key": "A!", "agent": "calc", "prompt": "x"}],
        [],
    ]
    for steps in bad:
        assert client.post("/api/workflows", json=DEF(steps), headers=operator).status_code == 422, steps
    _wf(client, operator, [{"key": "a", "agent": "calc", "prompt": "x"}])
    assert client.post("/api/workflows", json=DEF([{"key": "a", "agent": "calc", "prompt": "x"}]), headers=operator).status_code == 409


def test_retry_with_real_exponential_backoff_then_success(client, operator):
    new_agent(client, operator, name="flaky")
    wf = _wf(client, operator, [{"key": "s", "agent": "flaky", "prompt": "FLAKY retry-ok 2\nSAY recovered", "max_retries": 3, "backoff_seconds": 0.4, "backoff_factor": 2.0}])
    wr = _start(client, operator, wf["id"])
    assert wr["status"] == "succeeded" and wr["steps"][0]["attempts"] == 3
    with SessionLocal() as db:
        runs = db.scalars(select(Run).where(Run.workflow_run_id == wr["id"]).order_by(Run.id)).all()
    assert [r.status for r in runs] == ["failed", "failed", "succeeded"] and [r.attempt for r in runs] == [1, 2, 3]
    gap1 = (runs[1].created_at - runs[0].finished_at).total_seconds()
    gap2 = (runs[2].created_at - runs[1].finished_at).total_seconds()
    assert 0.4 <= gap1 < 0.9 and 0.8 <= gap2 < 1.4, (gap1, gap2)  # 0.4s then 0.8s


def test_failure_after_retries_skips_rest_and_resume_continues(client, operator):
    new_agent(client, operator, name="flaky")
    new_agent(client, operator, name="after", tools=[])
    wf = _wf(client, operator, [
        {"key": "s1", "agent": "flaky", "prompt": "FLAKY resume-key 3\nSAY first", "max_retries": 1, "backoff_seconds": 0.05},
        {"key": "s2", "agent": "after", "prompt": "SAY second {{steps.s1.output}}", "depends_on": ["s1"]},
    ])
    wr = _start(client, operator, wf["id"])
    assert wr["status"] == "failed" and "step 's1' failed" in wr["error"]
    assert [s["status"] for s in wr["steps"]] == ["failed", "skipped"] and wr["steps"][0]["attempts"] == 2
    assert client.post(f"/api/workflow-runs/{wr['id']}/resume", headers=operator).status_code == 202  # attempt 3 fails (counter=3), attempt 4 succeeds
    wr = client.get(f"/api/workflow-runs/{wr['id']}", headers=operator).json()
    assert wr["status"] == "succeeded" and [s["status"] for s in wr["steps"]] == ["succeeded", "succeeded"] and wr["steps"][0]["attempts"] == 4
    assert client.post(f"/api/workflow-runs/{wr['id']}/resume", headers=operator).status_code == 409  # not failed any more
    assert client.post("/api/workflow-runs/999/resume", headers=operator).status_code == 404


def test_step_timeout(client, operator):
    new_agent(client, operator, name="slow")
    wf = _wf(client, operator, [{"key": "s", "agent": "slow", "prompt": "SLEEP 1.3\nSAY late", "timeout_seconds": 1}])
    wr = _start(client, operator, wf["id"])
    with SessionLocal() as db:
        r = db.scalar(select(Run).where(Run.workflow_run_id == wr["id"]))
    assert wr["status"] == "failed" and r.status == "timed_out"


def test_step_approval_gate_via_api(client, operator, approver):
    new_agent(client, operator, name="calc")
    wf = _wf(client, operator, [
        {"key": "s1", "agent": "calc", "prompt": "SAY draft"},
        {"key": "s2", "agent": "calc", "prompt": "SAY publish {{steps.s1.output}}", "depends_on": ["s1"], "requires_approval": True},
    ])
    wr = _start(client, operator, wf["id"])
    assert wr["status"] == "waiting_approval" and [s["status"] for s in wr["steps"]] == ["succeeded", "waiting_approval"]
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    assert ap["tool_name"] == "step:s2"
    client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": True}, headers=approver)
    wr = client.get(f"/api/workflow-runs/{wr['id']}", headers=operator).json()
    assert wr["status"] == "succeeded" and wr["steps"][1]["output"] == "publish draft"


def test_step_approval_rejection_fails_workflow_without_retry(client, operator, approver):
    new_agent(client, operator, name="calc")
    wf = _wf(client, operator, [{"key": "s1", "agent": "calc", "prompt": "SAY x", "requires_approval": True, "max_retries": 3, "backoff_seconds": 0}])
    wr = _start(client, operator, wf["id"])
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": False}, headers=approver)
    wr = client.get(f"/api/workflow-runs/{wr['id']}", headers=operator).json()
    assert wr["status"] == "failed" and wr["steps"][0]["attempts"] == 1 and "rejected" in wr["error"]


def test_resume_after_rejected_gate_asks_again(client, operator, approver):
    new_agent(client, operator, name="calc")
    wf = _wf(client, operator, [{"key": "s1", "agent": "calc", "prompt": "SAY x", "requires_approval": True}])
    wr = _start(client, operator, wf["id"])
    ap = client.get("/api/approvals?status=pending", headers=approver).json()[0]
    client.post(f"/api/approvals/{ap['id']}/decision", json={"approve": False}, headers=approver)
    assert client.post(f"/api/workflow-runs/{wr['id']}/resume", headers=operator).status_code == 202
    wr = client.get(f"/api/workflow-runs/{wr['id']}", headers=operator).json()
    assert wr["status"] == "waiting_approval"  # the operator cannot override the rejection
    assert len(client.get("/api/approvals?status=pending", headers=approver).json()) == 1


def test_restart_recovery_makes_running_workflow_resumable(client, operator):
    from app import engine
    from app.models import Workflow, WorkflowRun

    new_agent(client, operator, name="calc")
    wf = _wf(client, operator, [{"key": "s1", "agent": "calc", "prompt": "SAY done"}])
    with SessionLocal() as db:  # simulate a worker killed mid-workflow
        wr = engine.start_workflow(db, db.get(Workflow, wf["id"]), "x", None)
        wid = wr.id
        assert db.get(WorkflowRun, wid).status == "running"
    engine.recover_interrupted()
    assert client.get(f"/api/workflow-runs/{wid}", headers=operator).json()["status"] == "failed"
    assert client.post(f"/api/workflow-runs/{wid}/resume", headers=operator).status_code == 202
    assert client.get(f"/api/workflow-runs/{wid}", headers=operator).json()["status"] == "succeeded"

