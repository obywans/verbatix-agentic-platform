import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost:5434/opa_test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only-0123456789abcdef")
os.environ["BOOTSTRAP_ADMIN_EMAIL"] = os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = ""  # never read a developer's .env
os.environ["RUN_EXECUTION"] = "inline"
os.environ["ENABLE_TEST_PROVIDER"] = "true"  # deterministic provider, tests only
os.environ["HTTP_GET_ALLOWED_DOMAINS"] = "127.0.0.1"
os.environ["HTTP_GET_MAX_BYTES"] = "100000"

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import SessionLocal, engine
from app.main import app
from app.models import Base, User
from app.security import create_token, hash_password

ROOT = Path(__file__).parent.parent
PY = sys.executable


@pytest.fixture(scope="session", autouse=True)
def migrated():
    """Build the schema through the real Alembic migrations (incl. CREATE EXTENSION vector), not create_all."""
    with engine.begin() as c:
        c.execute(text("drop schema public cascade; create schema public"))
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def clean():
    yield
    names = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with engine.begin() as c:
        c.execute(text(f"truncate {names} restart identity cascade"))


@pytest.fixture
def client():
    with TestClient(app) as c:  # the context manager runs the lifespan (seeds builtin tools)
        yield c


def make_user(role: str, email: str | None = None) -> dict:
    with SessionLocal() as db:
        u = User(email=email or f"{role}@example.com", password_hash=hash_password("correct-horse-battery"), role=role)
        db.add(u)
        db.commit()
        return {"Authorization": f"Bearer {create_token(u.id, u.role)}"}


@pytest.fixture
def admin(client):
    return make_user("admin")


@pytest.fixture
def operator(client):
    return make_user("operator")


@pytest.fixture
def approver(client):
    return make_user("approver")


@pytest.fixture
def viewer(client):
    return make_user("viewer")


class _H(BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):
        if self.path == "/hello":
            body = b"hello from the local test server"
        elif self.path == "/big":
            body = b"x" * 300_000
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://example.org/")
            self.end_headers()
            return
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="session")
def http_server():
    srv = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def new_agent(client, headers, name="a1", tools=("calculator",), collections=(), **kw):
    body = {"name": name, "instructions": "Be useful.", "provider": "test", "model": "scripted", "allowed_tools": list(tools), "allowed_collections": list(collections), **kw}
    r = client.post("/api/agents", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def run_agent(client, headers, agent_id, text_):
    r = client.post(f"/api/agents/{agent_id}/runs", json={"input": text_}, headers=headers)
    assert r.status_code == 202, r.text
    return client.get(f"/api/runs/{r.json()['id']}", headers=headers).json()


def events(client, headers, run_id):
    return client.get(f"/api/runs/{run_id}/events", headers=headers).json()
