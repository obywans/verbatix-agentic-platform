"""Run execution: the tool-calling loop, approval pauses, timeouts, and workflow orchestration. All state lives in PostgreSQL,
so a run paused for approval (or interrupted by a restart) can be continued by any worker."""

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import tools as toolreg
from app.config import get_settings
from app.db import SessionLocal
from app.llm import ProviderError, get_provider
from app.models import Agent, Approval, AuditLog, Run, RunEvent, Tool, Workflow, WorkflowRun, WorkflowStep, now

log = logging.getLogger("engine")
_pool: ThreadPoolExecutor | None = None

SYSTEM_TEMPLATE = (
    "{instructions}\n\nWork in steps. Before your first tool call, state a short numbered plan. Use only the tools you are given. "
    "If a tool result starts with ERROR, adapt your plan; do not repeat the same denied call. Finish with a clear final answer."
)


def dispatch(fn, *args) -> None:
    """Run fn(*args) in the background pool, or inline when RUN_EXECUTION=inline (tests)."""
    global _pool
    s = get_settings()
    if s.run_execution == "inline":
        fn(*args)
        return
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=s.max_workers, thread_name_prefix="runner")

    def guarded():
        try:
            fn(*args)
        except Exception:
            log.exception("background task crashed", extra={"fn": fn.__name__, "args": list(args)})

    _pool.submit(guarded)


def _trunc(v) -> str:
    t = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    n = get_settings().log_truncate
    return t if len(t) <= n else t[:n] + f"...[truncated {len(t) - n} chars]"


def _event(db: Session, run: Run, type_: str, status: str = "ok", **kw) -> RunEvent:
    seq = (db.scalar(select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run.id)) or 0) + 1
    for k in ("input", "output"):
        if kw.get(k) is not None:
            kw[k] = _trunc(kw[k])
    e = RunEvent(run_id=run.id, seq=seq, type=type_, status=status, **kw)
    db.add(e)
    db.flush()
    log.info(type_, extra={"run_id": run.id, "seq": seq, "status": status, **{k: v for k, v in kw.items() if k in ("tool_name", "latency_ms", "tokens_in", "tokens_out")}})
    return e


def _finish(db: Session, run: Run, status: str, output: str | None = None, error: str | None = None) -> None:
    run.status, run.output, run.error, run.finished_at = status, output, error, now()
    run.pending = None
    if error:
        _event(db, run, "error", "error", output=error)
    log.info("run_finished", extra={"run_id": run.id, "status": status, "steps": run.steps_taken})


def create_run(db: Session, agent: Agent, text: str, user_id: int | None, **kw) -> Run:
    run = Run(agent_id=agent.id, input=text, created_by=user_id, **kw)
    db.add(run)
    db.commit()
    return run


def execute_run(run_id: int) -> None:
    """Run (or continue) one agent run until it finishes or pauses for approval."""
    with SessionLocal() as db:
        claimed = db.execute(update(Run).where(Run.id == run_id, Run.status == "queued").values(status="running", started_at=func.coalesce(Run.started_at, now()))).rowcount
        db.commit()
        if not claimed:
            return
        run = db.get(Run, run_id)
        agent = db.get(Agent, run.agent_id)
        t0 = time.monotonic()
        try:
            _loop(db, run, agent, t0)
        except ProviderError as e:
            _finish(db, run, "failed", error=f"provider error: {e}")
        except TimeoutError as e:
            _finish(db, run, "timed_out", error=str(e))
        except Exception as e:  # noqa: BLE001 - never leave a run in "running"
            log.exception("run crashed", extra={"run_id": run.id})
            _finish(db, run, "failed", error=f"internal error: {type(e).__name__}: {e}")
        finally:
            run.active_seconds += time.monotonic() - t0
            db.commit()


def _remaining(run: Run, agent: Agent, t0: float) -> float:
    budget = run.timeout_override or agent.timeout_seconds
    left = budget - run.active_seconds - (time.monotonic() - t0)
    if left <= 0:
        raise TimeoutError(f"run exceeded its {budget}s time limit")
    return left


def _loop(db: Session, run: Run, agent: Agent, t0: float) -> None:
    provider = get_provider(agent.provider)
    if not run.messages:
        run.messages = [{"role": "user", "content": run.input}]
    system = SYSTEM_TEMPLATE.format(instructions=agent.instructions)
    pending = run.pending
    run.pending = None
    if pending and pending.get("calls"):
        if _process_calls(db, run, agent, pending["calls"], t0, approved_first=pending.get("decision") == "approved") == "waiting":
            return
    while True:
        if run.steps_taken >= agent.max_steps:
            _finish(db, run, "failed", error=f"max_steps ({agent.max_steps}) exceeded")
            return
        remaining = _remaining(run, agent, t0)
        tdefs = toolreg.visible_tools(db, agent)
        ts = time.monotonic()
        resp = provider.chat(agent.model, system, run.messages, tdefs, timeout=remaining)
        lat = (time.monotonic() - ts) * 1000
        _remaining(run, agent, t0)  # a reply that arrives after the deadline still counts as a timeout
        run.steps_taken += 1
        run.tokens_in += resp.tokens_in
        run.tokens_out += resp.tokens_out
        _event(db, run, "llm_call", input=f"{len(run.messages)} messages", output=resp.text or json.dumps(resp.tool_calls), latency_ms=lat, tokens_in=resp.tokens_in, tokens_out=resp.tokens_out)
        run.messages = [*run.messages, {"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls}]
        db.commit()
        if not resp.tool_calls:
            _finish(db, run, "succeeded", output=resp.text)
            return
        if _process_calls(db, run, agent, resp.tool_calls, t0) == "waiting":
            return


def _process_calls(db: Session, run: Run, agent: Agent, calls: list[dict], t0: float, approved_first: bool = False) -> str:
    for i, call in enumerate(calls):
        name, args = call["name"], call.get("arguments") or {}
        tool = db.get(Tool, name) if name in agent.allowed_tools else None
        if tool is not None and tool.requires_approval and not (approved_first and i == 0):
            ap = Approval(run_id=run.id, tool_name=name, arguments=args)
            db.add(ap)
            run.status, run.pending = "waiting_approval", {"calls": calls[i:], "decision": None}
            db.flush()
            _event(db, run, "approval_requested", tool_name=name, input=args, output=f"approval #{ap.id} pending")
            db.commit()
            return "waiting"
        ts = time.monotonic()
        status = "ok"
        try:
            _remaining(run, agent, t0)
            out = toolreg.execute(db, agent, name, args)
        except toolreg.ToolDenied as e:
            status, out = "denied", f"ERROR: denied: {e}"
        except toolreg.ToolError as e:
            status, out = "error", f"ERROR: {e}"
        lat = (time.monotonic() - ts) * 1000
        _event(db, run, "tool_denied" if status == "denied" else "tool_call", status, tool_name=name, input=args, output=out, latency_ms=lat)
        if status == "denied":
            db.add(AuditLog(user_id=run.created_by, action="tool_denied", target=f"run:{run.id}", detail={"tool": name, "agent": agent.name, "reason": out}))
            log.warning("tool call denied", extra={"run_id": run.id, "tool_name": name, "reason": out})
        run.messages = [*run.messages, {"role": "tool", "tool_call_id": call["id"], "name": name, "content": out}]
        db.commit()
    return "done"


def decide_approval(approval_id: int, approve: bool, user_id: int, comment: str | None) -> Approval | None:
    """Record the decision (None if already decided) and queue the continuation. Caller dispatches continue_after_decision."""
    with SessionLocal() as db:
        got = db.execute(
            update(Approval).where(Approval.id == approval_id, Approval.status == "pending")
            .values(status="approved" if approve else "rejected", decided_by=user_id, decided_at=now(), comment=comment)
        ).rowcount
        if not got:
            db.rollback()
            return None
        ap = db.get(Approval, approval_id)
        run = db.get(Run, ap.run_id)
        _event(db, run, "approval_decision", "ok", tool_name=ap.tool_name, output=f"{ap.status} by user {user_id}" + (f": {comment}" if comment else ""))
        db.add(AuditLog(user_id=user_id, action=f"approval_{ap.status}", target=f"run:{run.id}", detail={"approval_id": ap.id, "tool": ap.tool_name, "comment": comment}))
        if approve:
            run.status, run.pending = "queued", {**(run.pending or {}), "decision": "approved"}
        else:
            _finish(db, run, "rejected", error=f"approval #{ap.id} rejected by user {user_id}")
        db.commit()
        db.refresh(ap)
        return ap


def continue_after_decision(run_id: int) -> None:
    execute_run(run_id)
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        wr = run.workflow_run_id
    if wr:
        execute_workflow(wr)


# ---- workflows --------------------------------------------------------------------------------------------------
_REF = re.compile(r"\{\{\s*(input|steps\.([a-z0-9_-]+)\.output)\s*\}\}")


def render(template: str, wr_input: str, outputs: dict[str, str]) -> str:
    return _REF.sub(lambda m: wr_input if m[1] == "input" else outputs.get(m[2], ""), template)


def start_workflow(db: Session, wf: Workflow, text: str, user_id: int | None) -> WorkflowRun:
    wr = WorkflowRun(workflow_id=wf.id, input=text, created_by=user_id)
    db.add(wr)
    db.flush()
    db.add_all(WorkflowStep(workflow_run_id=wr.id, key=s["key"]) for s in wf.definition["steps"])
    db.commit()
    return wr


def execute_workflow(wr_id: int) -> None:
    """Idempotent driver: advances steps in dependency order, retries failures with backoff, stops at approvals, persists every transition."""
    with SessionLocal() as db:
        wr = db.get(WorkflowRun, wr_id)
        if wr.status in ("succeeded", "failed"):
            return
        wr.status = "running"
        db.commit()
        steps = db.get(Workflow, wr.workflow_id).definition["steps"]
        st = {s.key: s for s in db.scalars(select(WorkflowStep).where(WorkflowStep.workflow_run_id == wr_id))}
        for step in steps:  # validation guarantees definition order is a valid topological order
            s = st[step["key"]]
            if s.status in ("succeeded", "skipped"):
                continue
            if s.status == "failed" or any(st[d].status != "succeeded" for d in step.get("depends_on", [])):
                break
            outcome = _drive_step(db, wr, step, s, {k: v.output or "" for k, v in st.items() if v.status == "succeeded"})
            if outcome == "waiting":
                wr.status = "waiting_approval"
                db.commit()
                return
            if outcome == "failed":
                break
        else:
            wr.status, wr.finished_at = "succeeded", now()
            db.commit()
            return
        # a step failed: skip everything that has not finished, fail the workflow
        failed = next((s for s in st.values() if s.status == "failed"), None)
        for s in st.values():
            if s.status in ("pending", "running"):
                s.status = "skipped"
        wr.status, wr.finished_at = "failed", now()
        wr.error = f"step '{failed.key}' failed: {failed.error}" if failed else "workflow stopped"
        db.commit()
        log.warning("workflow failed", extra={"workflow_run_id": wr.id, "error": wr.error})


def _drive_step(db: Session, wr: WorkflowRun, step: dict, s: WorkflowStep, outputs: dict[str, str]) -> str:
    agent = db.scalar(select(Agent).where(Agent.name == step["agent"]))
    max_retries = step.get("max_retries", 0)
    run = db.get(Run, s.run_id) if s.run_id else None
    while True:
        if run is not None and run.status in ("waiting_approval", "queued", "running"):
            s.status = "waiting_approval"
            db.commit()
            return "waiting"  # paused for approval, or another worker is continuing it
        if run is not None and run.status == "succeeded":
            s.status, s.output = "succeeded", run.output
            db.commit()
            return "ok"
        if run is not None:  # the last attempt failed, timed out or was rejected
            if run.status == "rejected" or s.cycle_attempts > max_retries:
                s.status, s.error = "failed", run.error
                db.commit()
                return "failed"
            delay = step.get("backoff_seconds", 1.0) * step.get("backoff_factor", 2.0) ** (s.cycle_attempts - 1)
            log.info("step retry scheduled", extra={"workflow_run_id": wr.id, "step": s.key, "attempt": s.attempts, "delay_s": delay})
            db.commit()
            time.sleep(delay)
        s.attempts += 1
        s.cycle_attempts += 1
        run = create_run(db, agent, render(step["prompt"], wr.input, outputs), wr.created_by, workflow_run_id=wr.id, step_key=s.key, attempt=s.attempts, timeout_override=step.get("timeout_seconds"))
        s.run_id, s.status = run.id, "running"
        if step.get("requires_approval") and s.cycle_attempts == 1:  # a resume asks again: an operator cannot override a rejection
            ap = Approval(run_id=run.id, tool_name=f"step:{s.key}", arguments={"prompt": run.input})
            db.add(ap)
            run.status, run.pending = "waiting_approval", {"calls": [], "decision": None}
            db.flush()
            _event(db, run, "approval_requested", tool_name=f"step:{s.key}", output=f"approval #{ap.id} pending")
            s.status = "waiting_approval"
            db.commit()
            return "waiting"
        db.commit()
        execute_run(run.id)
        db.refresh(run)


def recover_interrupted() -> int:
    """At startup: runs and workflow runs left in 'running' by a stopped process cannot continue safely; mark them failed (workflows can then be resumed)."""
    with SessionLocal() as db:
        n = db.execute(update(Run).where(Run.status == "running").values(status="failed", error="interrupted by server restart", finished_at=now())).rowcount
        db.execute(update(WorkflowRun).where(WorkflowRun.status == "running").values(status="failed", error="interrupted by server restart", finished_at=now()))
        db.commit()
        return n


def resume_workflow(wr_id: int) -> bool:
    with SessionLocal() as db:
        wr = db.get(WorkflowRun, wr_id)
        if wr is None or wr.status != "failed":
            return False
        for s in db.scalars(select(WorkflowStep).where(WorkflowStep.workflow_run_id == wr_id)):
            if s.status in ("failed", "skipped", "running"):
                s.status, s.cycle_attempts, s.error = "pending", 0, None
                if s.run_id and (r := db.get(Run, s.run_id)) and r.status in ("failed", "timed_out", "rejected"):
                    s.run_id = None  # start a fresh run; the old attempts stay in the log
        wr.status, wr.error, wr.finished_at = "running", None, None
        db.commit()
        return True

