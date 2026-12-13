from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import engine
from app.db import get_db
from app.deps import ANY, OPERATE, require
from app.models import Agent, User, Workflow, WorkflowRun, WorkflowStep
from app.schemas import RunIn, WorkflowIn, WorkflowOut, WorkflowRunDetail, WorkflowRunOut

router = APIRouter(prefix="/api")


@router.post("/workflows", response_model=WorkflowOut, status_code=201)
def create(body: WorkflowIn, db: Session = Depends(get_db), _: User = Depends(require(*OPERATE))):
    known = set(db.scalars(select(Agent.name)))
    if missing := sorted({s.agent for s in body.steps} - known):
        raise HTTPException(422, f"unknown agents: {missing}")
    wf = Workflow(name=body.name, definition={"steps": [s.model_dump() for s in body.steps]})
    db.add(wf)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "workflow name already exists") from None
    return wf


@router.get("/workflows", response_model=list[WorkflowOut])
def list_(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(Workflow).order_by(Workflow.id)).all()


@router.post("/workflows/{wid}/runs", response_model=WorkflowRunOut, status_code=202)
def start(wid: int, body: RunIn, db: Session = Depends(get_db), user: User = Depends(require(*OPERATE))):
    wf = db.get(Workflow, wid)
    if wf is None:
        raise HTTPException(404, "workflow not found")
    wr = engine.start_workflow(db, wf, body.input, user.id)
    engine.dispatch(engine.execute_workflow, wr.id)
    db.refresh(wr)
    return wr


@router.get("/workflow-runs", response_model=list[WorkflowRunOut])
def list_runs(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(WorkflowRun).order_by(WorkflowRun.id.desc()).limit(50)).all()


def _wr(db: Session, wid: int) -> WorkflowRun:
    wr = db.get(WorkflowRun, wid)
    if wr is None:
        raise HTTPException(404, "workflow run not found")
    return wr


@router.get("/workflow-runs/{wid}", response_model=WorkflowRunDetail)
def get_run(wid: int, db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    wr = _wr(db, wid)
    steps = db.scalars(select(WorkflowStep).where(WorkflowStep.workflow_run_id == wid).order_by(WorkflowStep.id)).all()
    return {**WorkflowRunOut.model_validate(wr).model_dump(), "steps": steps}


@router.post("/workflow-runs/{wid}/resume", response_model=WorkflowRunOut, status_code=202)
def resume(wid: int, db: Session = Depends(get_db), _: User = Depends(require(*OPERATE))):
    wr = _wr(db, wid)
    if not engine.resume_workflow(wid):
        raise HTTPException(409, f"only failed workflow runs can be resumed (status: {wr.status})")
    engine.dispatch(engine.execute_workflow, wid)
    db.refresh(wr)
    return wr
