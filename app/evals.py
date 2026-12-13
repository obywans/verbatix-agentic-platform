import re

from sqlalchemy import select

from app import engine
from app.db import SessionLocal
from app.models import Agent, EvalCase, EvalResult, EvalRun, Run, RunEvent


def _ok(t: str, v, text: str, used: list[str], steps: int) -> bool:
    if t == "contains":
        return v.lower() in text.lower()
    if t == "not_contains":
        return v.lower() not in text.lower()
    if t == "regex":
        return re.search(v, text) is not None
    if t == "tool_used":
        return v in used
    if t == "tool_not_used":
        return v not in used
    return steps <= v  # max_steps


def check(criteria: list[dict], run: Run, tools_used: list[str]) -> list[dict]:
    out = [{"criterion": "status == succeeded", "passed": run.status == "succeeded", "actual": run.status}]
    for c in criteria:
        ok = _ok(c["type"], c.get("value"), run.output or "", tools_used, run.steps_taken)
        out.append({"criterion": f"{c['type']}: {c.get('value')}", "passed": ok, "actual": run.steps_taken if c["type"] == "max_steps" else None})
    return out


def execute_eval_run(eval_run_id: int, user_id: int | None) -> None:
    with SessionLocal() as db:
        er = db.get(EvalRun, eval_run_id)
        agent = db.get(Agent, er.agent_id)
        cases = db.scalars(select(EvalCase).where(EvalCase.agent_id == agent.id).order_by(EvalCase.id)).all()
        lats, tokens, passed = [], 0, 0
        for case in cases:
            run = engine.create_run(db, agent, case.input, user_id)
            engine.execute_run(run.id)
            db.refresh(run)
            used = [e.tool_name for e in db.scalars(select(RunEvent).where(RunEvent.run_id == run.id, RunEvent.type == "tool_call")) if e.status == "ok"]
            details = check(case.criteria, run, used)
            if run.status == "waiting_approval":
                details[0]["actual"] = "waiting_approval (evals never auto-approve)"
            ok = all(d["passed"] for d in details)
            lat = run.active_seconds * 1000
            tok = run.tokens_in + run.tokens_out
            db.add(EvalResult(eval_run_id=er.id, case_id=case.id, run_id=run.id, passed=ok, details=details, latency_ms=lat, tokens=tok))
            lats.append(lat)
            tokens += tok
            passed += ok
        er.total, er.passed, er.total_tokens = len(cases), passed, tokens
        er.success_rate = passed / len(cases) if cases else None
        er.avg_latency_ms = sum(lats) / len(lats) if lats else None
        er.status = "done"
        db.commit()
