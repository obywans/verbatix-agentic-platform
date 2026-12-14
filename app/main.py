import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from app import engine
from app.config import get_settings
from app.db import SessionLocal
from app.logging_conf import setup_logging
from app.models import User
from app.routers import admin, agents, knowledge, workflows
from app.security import hash_password
from app.tools import sync_builtins

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    with SessionLocal() as db:
        sync_builtins(db)
        if s.bootstrap_admin_email and len(s.bootstrap_admin_password) >= 12 and not db.scalar(select(func.count()).select_from(User)):
            db.add(User(email=s.bootstrap_admin_email.lower(), password_hash=hash_password(s.bootstrap_admin_password), role="admin"))
            db.commit()
            log.info("bootstrap admin created")
    n = engine.recover_interrupted()
    if n:
        log.warning("marked interrupted runs as failed", extra={"count": n})
    yield


app = FastAPI(
    title="Verbatix Agentic Platform",
    version="0.2.1",
    description="Agent orchestration with explicit permissions: agents, runs, workflows, document search, human approvals and evals. "
    "Authenticate with POST /api/auth/login and send the returned token as 'Authorization: Bearer <token>'.",
    lifespan=lifespan,
)


@app.middleware("http")
async def access_log(request: Request, call_next):
    t = time.monotonic()
    resp = await call_next(request)
    if not request.url.path.startswith("/static"):
        log.info("request", extra={"method": request.method, "path": request.url.path, "status": resp.status_code, "ms": round((time.monotonic() - t) * 1000, 1)})
    return resp


@app.get("/health", tags=["ops"])
def health():
    try:
        with SessionLocal() as db:
            db.execute(text("select 1"))
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}


for r in (admin.router, agents.router, knowledge.router, workflows.router):
    app.include_router(r)

app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
