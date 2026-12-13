"""End-to-end checks against a RUNNING stack (docker compose) through the public HTTP API only.
Usage: python scripts/verify_stack.py http://localhost:8000 ADMIN_EMAIL ADMIN_PASSWORD [section ...]
Prints every request/response summary so the output can be pasted into docs/VERIFICATION.md. The stack must run with ENABLE_TEST_PROVIDER=true
for the sections that need deterministic agent behaviour (marked TEST PROVIDER)."""

import json
import sys
import time

import httpx

BASE, ADMIN_EMAIL, ADMIN_PW = sys.argv[1], sys.argv[2], sys.argv[3]
ONLY = set(sys.argv[4:])
c = httpx.Client(base_url=BASE, timeout=60)
H: dict[str, dict] = {}


def show(label, r, keys=None, maxlen=260):
    try:
        body = r.json()
    except Exception:
        body = r.text
    if keys and isinstance(body, dict):
        body = {k: body.get(k) for k in keys}
    s = json.dumps(body, ensure_ascii=False, default=str)
    print(f"{label} -> {r.status_code} {s[:maxlen]}{'...' if len(s) > maxlen else ''}")
    return r


def call(method, path, who="admin", label=None, keys=None, **kw):
    r = c.request(method, path, headers=H.get(who, {}), **kw)
    show(label or f"{method} {path} [{who}]", r, keys)
    return r


def wait(path, who, done, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        r = c.get(path, headers=H[who]).json()
        if done(r):
            return r
        time.sleep(0.3)
    raise SystemExit(f"TIMEOUT waiting for {path}")


def section(name):
    print(f"\n=== {name} ===")
    return not ONLY or name.split()[0] in ONLY


def setup():
    tok = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW}).json()["access_token"]
    H["admin"] = {"Authorization": f"Bearer {tok}"}
    for role in ("operator", "approver", "viewer"):
        email = f"{role}@verify.example.com"
        r = c.post("/api/users", headers=H["admin"], json={"email": email, "password": "verify-pass-0123456", "role": role})
        assert r.status_code in (201, 409), r.text
        H[role] = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"email": email, "password": "verify-pass-0123456"}).json()["access_token"]}


setup()

if section("errors 401 403 404 409 422"):
    call("GET", "/api/agents", who="none", label="no token")
    c.headers["Authorization"] = "Bearer garbage"
    show("garbage token GET /api/agents", c.get("/api/agents"))
    del c.headers["Authorization"]
    call("POST", "/api/agents", who="viewer", json={}, label="viewer creates agent")
    call("POST", "/api/users", who="operator", json={"email": "x@example.com", "password": "long-enough-pass", "role": "viewer"}, label="operator creates user")
    call("POST", "/api/approvals/1/decision", who="operator", json={"approve": True}, label="operator decides approval")
    call("GET", "/api/agents/99999", who="viewer")
    call("POST", "/api/agents", who="operator", json={"name": "bad", "instructions": "i", "provider": "nope", "model": "m"}, label="invalid provider")
    call("POST", "/api/agents", who="operator", json={"name": "bad", "instructions": "i", "provider": "test", "model": "m", "allowed_tools": ["ghost"]}, label="unknown tool in allowlist")
    call("POST", "/api/users", json={"email": "operator@verify.example.com", "password": "verify-pass-0123456", "role": "viewer"}, label="duplicate user")
    print("docs:", c.get("/docs").status_code, "openapi paths:", len(c.get("/openapi.json").json()["paths"]))

if section("rag pgvector"):
    cid = call("POST", "/api/collections", json={"name": "handbook"}, keys=["id", "name"]).json()["id"]
    for title, text in {
        "Expenses": "Expenses above 500 EUR need written approval from the department head. Receipts must be uploaded within 14 days. Taxi rides are reimbursed when public transport is unavailable.",
        "Remote work": "Employees may work remotely up to three days per week. Core hours are 10:00 to 15:00 Central European Time. Equipment is shipped to the home address on request.",
    }.items():
        call("POST", f"/api/collections/{cid}/documents", json={"title": title, "text": text}, keys=["chunks", "document"], label=f"ingest '{title}'")
    print("search: 'how many days can I work from home?'")
    r = c.get(f"/api/collections/{cid}/search", params={"q": "how many days can I work from home?", "k": 2}, headers=H["viewer"])
    for h in r.json():
        print({k: h[k] for k in ("document_id", "chunk_id", "chunk_index", "document_title", "score")}, "|", h["text"][:70])

if section("http real http_get"):
    a = call("POST", "/api/agents", who="operator", json={"name": "web", "instructions": "Fetch pages.", "provider": "test", "model": "scripted", "allowed_tools": ["http_get", "calculator"]}, keys=["id"]).json()
    if "id" not in a:
        a = next(x for x in c.get("/api/agents", headers=H["admin"]).json() if x["name"] == "web")
    for url in ("https://example.com/", "https://example.org/"):
        r = c.post(f"/api/agents/{a['id']}/runs", headers=H["operator"], json={"input": f'CALL http_get {{"url": "{url}"}}'}).json()
        run = wait(f"/api/runs/{r['id']}", "viewer", lambda x: x["status"] not in ("queued", "running"))
        ev = c.get(f"/api/runs/{r['id']}/events", headers=H["viewer"]).json()
        t = next(e for e in ev if e["type"] in ("tool_call", "tool_denied"))
        print(f"{url} -> run {run['status']}; event {t['type']}/{t['status']}: {t['output'][:90]!r}")

if section("mcp"):
    r = call("POST", "/api/mcp-servers", json={"name": "demo", "command": "python", "args": ["-m", "app.mcp_demo_server"]}, keys=["id", "name", "command"])
    sid = r.json().get("id") or next(x["id"] for x in c.get("/api/mcp-servers", headers=H["admin"]).json() if x["name"] == "demo")
    call("POST", "/api/mcp-servers", json={"name": "evil", "command": "bash", "args": ["-c", "id"]}, label="command not allowlisted")
    d = c.post(f"/api/mcp-servers/{sid}/discover", headers=H["admin"]).json()
    print("discovered:", [(t["name"], t["requires_approval"]) for t in d])
    call("PATCH", "/api/tools/demo__word_count", json={"requires_approval": False}, keys=["name", "requires_approval"])
    a = call("POST", "/api/agents", who="operator", json={"name": "mcpuser", "instructions": "Use MCP.", "provider": "test", "model": "scripted", "allowed_tools": ["demo__word_count"]}, keys=["id"]).json()
    a = a if "id" in a else next(x for x in c.get("/api/agents", headers=H["admin"]).json() if x["name"] == "mcpuser")
    r = c.post(f"/api/agents/{a['id']}/runs", headers=H["operator"], json={"input": 'CALL demo__word_count {"text": "one two three four"}'}).json()
    run = wait(f"/api/runs/{r['id']}", "viewer", lambda x: x["status"] not in ("queued", "running"))
    print("MCP agent run:", run["status"], run["output"])

if section("approval human approval via API (TEST PROVIDER)"):
    call("PATCH", "/api/tools/calculator", json={"requires_approval": True}, keys=["name", "requires_approval"])
    a = next(x for x in c.get("/api/agents", headers=H["admin"]).json() if x["name"] == "web")
    r = c.post(f"/api/agents/{a['id']}/runs", headers=H["operator"], json={"input": 'CALL calculator {"expression": "(1200+300)*2"}'}).json()
    run = wait(f"/api/runs/{r['id']}", "viewer", lambda x: x["status"] == "waiting_approval")
    print("run status:", run["status"])
    ap = c.get("/api/approvals?status=pending", headers=H["approver"]).json()[0]
    print("pending approval:", {k: ap[k] for k in ("id", "run_id", "tool_name", "arguments", "status")})
    call("POST", f"/api/approvals/{ap['id']}/decision", who="operator", json={"approve": True}, label="operator tries to approve")
    call("POST", f"/api/approvals/{ap['id']}/decision", who="approver", json={"approve": True, "comment": "checked"}, keys=["id", "status", "decided_by", "comment"], label="approver approves")
    run = wait(f"/api/runs/{r['id']}", "viewer", lambda x: x["status"] not in ("queued", "running", "waiting_approval"))
    print("after approval:", run["status"], run["output"])
    call("POST", f"/api/approvals/{ap['id']}/decision", who="approver", json={"approve": False}, label="second decision")
    call("PATCH", "/api/tools/calculator", json={"requires_approval": False}, keys=["name", "requires_approval"])

if section("permissions denied calls (TEST PROVIDER)"):
    a = next(x for x in c.get("/api/agents", headers=H["admin"]).json() if x["name"] == "mcpuser")
    r = c.post(f"/api/agents/{a['id']}/runs", headers=H["operator"], json={"input": 'CALL http_get {"url": "https://example.com/"}'}).json()
    run = wait(f"/api/runs/{r['id']}", "viewer", lambda x: x["status"] not in ("queued", "running"))
    for e in c.get(f"/api/runs/{r['id']}/events", headers=H["viewer"]).json():
        print(e["seq"], e["type"], e["status"], e["tool_name"], (e["output"] or "")[:90])
    print("denied events API:", [(e["run_id"], e["tool_name"]) for e in c.get("/api/events?type=tool_denied", headers=H["viewer"]).json()][:3])

if section("workflow retry backoff (real provider failure)"):
    # provider=ollama with nothing listening: a genuine connection failure each attempt, no test provider involved
    ag = call("POST", "/api/agents", who="operator", json={"name": "ollama-down", "instructions": "x", "provider": "ollama", "model": "none"}, keys=["id"]).json()
    wf = call("POST", "/api/workflows", who="operator", json={"name": "retry-demo", "steps": [{"key": "s1", "agent": "ollama-down", "prompt": "hello", "max_retries": 2, "backoff_seconds": 2, "backoff_factor": 2}]}, keys=["id", "name"]).json()
    wr = c.post(f"/api/workflows/{wf['id']}/runs", headers=H["operator"], json={"input": "go"}).json()
    wr = wait(f"/api/workflow-runs/{wr['id']}", "viewer", lambda x: x["status"] in ("failed", "succeeded"), 90)
    print("workflow:", wr["status"], "|", wr["error"][:120])
    runs = sorted([r for r in c.get("/api/runs?limit=50", headers=H["viewer"]).json() if r["workflow_run_id"] == wr["id"]], key=lambda r: r["id"])
    from datetime import datetime

    ts = lambda s: datetime.fromisoformat(s)  # noqa: E731
    for r in runs:
        print(f"attempt {r['attempt']}: {r['status']} created={r['created_at']} finished={r['finished_at']} error={r['error'][:60]!r}")
    for p, q in zip(runs, runs[1:], strict=False):
        print(f"gap before attempt {q['attempt']}: {(ts(q['created_at']) - ts(p['finished_at'])).total_seconds():.2f}s")

if section("evals metrics (TEST PROVIDER)"):
    a = next(x for x in c.get("/api/agents", headers=H["admin"]).json() if x["name"] == "web")
    for case in (
        {"name": "calc 6*7", "input": 'CALL calculator {"expression": "6*7"}', "criteria": [{"type": "contains", "value": "42"}, {"type": "tool_used", "value": "calculator"}]},
        {"name": "must fail", "input": 'CALL calculator {"expression": "1+1"}', "criteria": [{"type": "contains", "value": "999"}]},
    ):
        c.post(f"/api/agents/{a['id']}/eval-cases", headers=H["operator"], json=case)
    er = c.post(f"/api/agents/{a['id']}/evals/run", headers=H["operator"]).json()
    er = wait(f"/api/eval-runs/{er['id']}", "viewer", lambda x: x["status"] == "done")
    print({k: er[k] for k in ("total", "passed", "success_rate", "avg_latency_ms", "total_tokens")})
    m = c.get("/api/metrics", headers=H["viewer"]).json()
    print({k: m[k] for k in ("runs_by_status", "runs_total", "pending_approvals", "denied_calls", "tokens_in", "tokens_out")})
