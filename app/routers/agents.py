from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import engine, evals
from app.db import get_db
from app.deps import ADMIN, ANY, APPROVE, OPERATE, require
from app.models import Agent, Approval, AuditLog, Collection, EvalCase, EvalResult, EvalRun, Run, RunEvent, Tool, User, now
from app.schemas import (
    AgentIn,
    AgentOut,
    ApprovalOut,
    DecisionIn,
    EvalCaseIn,
    EvalCaseOut,
    EvalRunDetail,
    EvalRunOut,
    EventOut,
    RunIn,
    RunOut,
)

router = APIRouter(prefix="/api")


def _validate_refs(db: Session, body: AgentIn) -> None:
    unknown = [t for t in body.allowed_tools if db.get(Tool, t) is None]
    if unknown:
        raise HTTPException(422, f"unknown tools: {unknown}")
    known = set(db.scalars(select(Collection.name)))
    if missing := [c for c in body.allowed_collections if c not in known]:
        raise HTTPException(422, f"unknown collections: {missing}")


def _get_agent(db: Session, agent_id: int) -> Agent:
    a = db.get(Agent, agent_id)
    if a is None:
        raise HTTPException(404, "agent not found")
    return a


@router.post("/agents", response_model=AgentOut, status_code=201)
def create_agent(body: AgentIn, db: Session = Depends(get_db), user: User = Depends(require(*OPERATE))):
    _validate_refs(db, body)
    a = Agent(**body.model_dump())
    db.add(a)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "agent name already exists") from None
    db.add(AuditLog(user_id=user.id, action="agent_created", target=f"agent:{a.id}", detail={"tools": a.allowed_tools, "collections": a.allowed_collections}))
    db.commit()
    return a


@router.get("/agents", response_model=list[AgentOut])
def list_agents(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(Agent).order_by(Agent.id)).all()


@router.get("/agents/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return _get_agent(db, agent_id)


@router.put("/agents/{agent_id}", response_model=AgentOut)
def update_agent(agent_id: int, body: AgentIn, db: Session = Depends(get_db), user: User = Depends(require(*OPERATE))):
    a = _get_agent(db, agent_id)
    _validate_refs(db, body)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    db.add(AuditLog(user_id=user.id, action="agent_updated", target=f"agent:{a.id}", detail={"tools": a.allowed_tools, "collections": a.allowed_collections}))
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "agent name already exists") from None
    return a


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: int, db: Session = Depends(get_db), user: User = Depends(require(*ADMIN))):
    a = _get_agent(db, agent_id)
    db.delete(a)
    db.add(AuditLog(user_id=user.id, action="agent_deleted", target=f"agent:{agent_id}", detail={"name": a.name}))
    db.commit()


# ---- runs -------------------------------------------------------------------------------------------------------
@router.post("/agents/{agent_id}/runs", response_model=RunOut, status_code=202)
def start_run(agent_id: int, body: RunIn, db: Session = Depends(get_db), user: User = Depends(require(*OPERATE))):
    a = _get_agent(db, agent_id)
    run = engine.create_run(db, a, body.input, user.id)
    engine.dispatch(engine.execute_run, run.id)
    db.refresh(run)
    return run


@router.get("/runs", response_model=list[RunOut])
def list_runs(status: str | None = None, agent_id: int | None = None, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    q = select(Run).order_by(Run.id.desc()).limit(limit)
    if status:
        q = q.where(Run.status == status)
    if agent_id:
        q = q.where(Run.agent_id == agent_id)
    return db.scalars(q).all()


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    r = db.get(Run, run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    return r


@router.get("/runs/{run_id}/events", response_model=list[EventOut])
def run_events(run_id: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    if db.get(Run, run_id) is None:
        raise HTTPException(404, "run not found")
    return db.scalars(select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.seq)).all()


@router.get("/events", response_model=list[EventOut])
def list_events(type: str | None = None, limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    q = select(RunEvent).order_by(RunEvent.id.desc()).limit(limit)
    if type:
        q = q.where(RunEvent.type == type)
    return db.scalars(q).all()


# ---- approvals --------------------------------------------------------------------------------------------------
@router.get("/approvals", response_model=list[ApprovalOut])
def list_approvals(status: str | None = None, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    q = select(Approval).order_by(Approval.id.desc()).limit(200)
    if status:
        q = q.where(Approval.status == status)
    return db.scalars(q).all()


@router.post("/approvals/{approval_id}/decision", response_model=ApprovalOut)
def decide(approval_id: int, body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require(*APPROVE))):
    ap = db.get(Approval, approval_id)
    if ap is None:
        raise HTTPException(404, "approval not found")
    done = engine.decide_approval(approval_id, body.approve, user.id, body.comment)
    db.expire_all()
    if done is None:
        raise HTTPException(409, f"approval already {db.get(Approval, approval_id).status}")
    if body.approve:
        engine.dispatch(engine.continue_after_decision, done.run_id)
    else:
        run = db.get(Run, done.run_id)
        if run.workflow_run_id:
            engine.dispatch(engine.execute_workflow, run.workflow_run_id)
    return db.get(Approval, approval_id)


# ---- evals ------------------------------------------------------------------------------------------------------
@router.post("/agents/{agent_id}/eval-cases", response_model=EvalCaseOut, status_code=201)
def add_case(agent_id: int, body: EvalCaseIn, db: Session = Depends(get_db), _: User = Depends(require(*OPERATE))):
    _get_agent(db, agent_id)
    c = EvalCase(agent_id=agent_id, **body.model_dump())
    db.add(c)
    db.commit()
    return c


@router.get("/agents/{agent_id}/eval-cases", response_model=list[EvalCaseOut])
def list_cases(agent_id: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    _get_agent(db, agent_id)
    return db.scalars(select(EvalCase).where(EvalCase.agent_id == agent_id).order_by(EvalCase.id)).all()


@router.post("/agents/{agent_id}/evals/run", response_model=EvalRunOut, status_code=202)
def run_evals(agent_id: int, db: Session = Depends(get_db), user: User = Depends(require(*OPERATE))):
    _get_agent(db, agent_id)
    if not db.scalar(select(func.count()).select_from(EvalCase).where(EvalCase.agent_id == agent_id)):
        raise HTTPException(409, "agent has no eval cases")
    er = EvalRun(agent_id=agent_id)
    db.add(er)
    db.commit()
    engine.dispatch(evals.execute_eval_run, er.id, user.id)
    db.refresh(er)
    return er


@router.get("/eval-runs", response_model=list[EvalRunOut])
def list_eval_runs(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(50)).all()


@router.get("/eval-runs/{eval_run_id}", response_model=EvalRunDetail)
def get_eval_run(eval_run_id: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    er = db.get(EvalRun, eval_run_id)
    if er is None:
        raise HTTPException(404, "eval run not found")
    res = db.scalars(select(EvalResult).where(EvalResult.eval_run_id == er.id).order_by(EvalResult.id)).all()
    return {**EvalRunOut.model_validate(er).model_dump(), "results": res}


# ---- metrics ----------------------------------------------------------------------------------------------------
@router.get("/metrics")
def metrics(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    by_status = dict(db.execute(select(Run.status, func.count()).group_by(Run.status)).all())
    fin = db.execute(select(func.avg(Run.active_seconds), func.coalesce(func.sum(Run.tokens_in), 0), func.coalesce(func.sum(Run.tokens_out), 0)).where(Run.finished_at.is_not(None))).one()
    tools = db.execute(select(RunEvent.tool_name, RunEvent.status, func.count()).where(RunEvent.type.in_(("tool_call", "tool_denied"))).group_by(RunEvent.tool_name, RunEvent.status)).all()
    latest = db.scalars(select(EvalRun).where(EvalRun.status == "done").order_by(EvalRun.id.desc()).limit(10)).all()
    names = dict(db.execute(select(Agent.id, Agent.name)).all())
    return {
        "runs_by_status": by_status,
        "runs_total": sum(by_status.values()),
        "avg_run_latency_ms": round(fin[0] * 1000, 1) if fin[0] is not None else None,
        "tokens_in": int(fin[1]),
        "tokens_out": int(fin[2]),
        "pending_approvals": db.scalar(select(func.count()).select_from(Approval).where(Approval.status == "pending")),
        "denied_calls": db.scalar(select(func.count()).select_from(RunEvent).where(RunEvent.type == "tool_denied")),
        "tool_calls": [{"tool": t, "status": s, "count": n} for t, s, n in tools],
        "latest_evals": [
            {
                "id": e.id, "agent": names.get(e.agent_id), "success_rate": e.success_rate, "passed": e.passed, "total": e.total,
                "avg_latency_ms": e.avg_latency_ms, "total_tokens": e.total_tokens, "at": e.created_at,
            }
            for e in latest
        ],
        "generated_at": now(),
    }
