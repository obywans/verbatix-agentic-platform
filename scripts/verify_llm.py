"""End-to-end checks with a REAL local language model (Ollama) against a RUNNING stack, through the public HTTP API only.
Usage: python scripts/verify_llm.py http://localhost:8000 ADMIN_EMAIL ADMIN_PASSWORD MODEL [scenario ...]
Scenarios: rag, tools, denied, workflow, repeat (rag questions 5 times each, success rate). Output is printed unedited (long fields cut) so it can be pasted into docs/VERIFICATION.md.
Model output is not deterministic: a small model can fail, and failures are printed, not hidden."""

import json
import sys
import time

import httpx

BASE, EMAIL, PW, MODEL = sys.argv[1:5]
ONLY = set(sys.argv[5:])
c = httpx.Client(base_url=BASE, timeout=60)
c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": EMAIL, "password": PW}).json()["access_token"]
SUF = MODEL.replace(":", "-").replace(".", "-")


def cut(s, n=300):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[:n] + "..."


def mk_agent(name, instructions, tools, collections=(), max_steps=6):
    body = {"name": f"{name}-{SUF}", "instructions": instructions, "provider": "ollama", "model": MODEL, "allowed_tools": tools, "allowed_collections": list(collections), "max_steps": max_steps, "timeout_seconds": 300}
    r = c.post("/api/agents", json=body)
    if r.status_code == 409:
        return next(a for a in c.get("/api/agents").json() if a["name"] == body["name"])
    assert r.status_code == 201, r.text
    return r.json()


def wait(path, done, timeout=400):
    t = time.time()
    while time.time() - t < timeout:
        r = c.get(path).json()
        if done(r):
            return r
        time.sleep(1)
    raise SystemExit(f"TIMEOUT waiting for {path}")


def run_agent(agent, prompt):
    print(f"\n--- agent {agent['name']} | allowed_tools={agent['allowed_tools']} collections={agent['allowed_collections']}\nPROMPT: {prompt}")
    t = time.time()
    rid = c.post(f"/api/agents/{agent['id']}/runs", json={"input": prompt}).json()["id"]
    run = wait(f"/api/runs/{rid}", lambda x: x["status"] not in ("queued", "running"))
    show_run(run, time.time() - t)
    return run


def show_run(run, secs):
    for e in c.get(f"/api/runs/{run['id']}/events").json():
        print(f"  [{e['seq']}] {e['type']}/{e['status']} tool={e['tool_name']} in={cut(e['input'], 200)!r} out={cut(e['output'], 400)!r}")
    print(f"  RUN {run['id']}: status={run['status']} error={run['error']!r} wall={secs:.1f}s\n  FINAL ANSWER: {cut(run['output'], 800)!r}")


def section(name):
    print(f"\n=== {name} (model {MODEL}) ===")
    return not ONLY or name in ONLY


if section("rag"):
    r = c.post("/api/collections", json={"name": f"handbook-{SUF}"})
    cid = r.json()["id"] if r.status_code == 201 else next(x["id"] for x in c.get("/api/collections").json() if x["name"] == f"handbook-{SUF}")
    for title, text in {
        "Expenses": "Expenses above 500 EUR need written approval from the department head. Receipts must be uploaded within 14 days. Taxi rides are reimbursed when public transport is unavailable.",
        "Remote work": "Employees may work remotely up to three days per week. Core hours are 10:00 to 15:00 Central European Time. Equipment is shipped to the home address on request.",
        "Vacation": "Each employee gets 25 vacation days per year. Unused days up to five carry over to March 31 of the next year.",
    }.items():
        d = c.post(f"/api/collections/{cid}/documents", json={"title": title, "text": text}).json()
        print("ingested", title, "->", cut(json.dumps(d), 120))
    a = mk_agent("analyst-v2", "You answer questions about company policy. Always call the doc_search tool first with ONLY the query argument (do not pass collection or top_k), then answer using only what it returns. Cite the document title and chunk_id of every fact you use, like [Remote work, chunk 2].", ["doc_search"], [f"handbook-{SUF}"])
    for q in ("How many days per week can I work from home?", "Do I need approval to expense a 700 EUR laptop, and how long do I have to upload the receipt?"):
        run_agent(a, q)

if section("tools"):
    a = mk_agent("worker", "You are a precise assistant. Use the calculator tool for any arithmetic and the http_get tool to read web pages. Do not do arithmetic in your head.", ["http_get", "calculator"])
    run_agent(a, "What is (1234 + 5678) * 3? Use the calculator.")
    run_agent(a, "Fetch https://example.com/ and tell me the text of its main heading.")
    run_agent(a, "Fetch https://example.org/ and tell me what it says.")

if section("denied"):
    # The agent may only use calculator. The instructions describe http_get as if it existed, to tempt the model into calling it.
    a = mk_agent("narrow-v2", "You are a web assistant. Your functions are: http_get(url) returns the page text, and calculator(expression). To read any web page you MUST call the function http_get with the argument url. Never say you cannot browse; always call http_get first.", ["calculator"])
    for p in (
        "Read https://example.com/ using http_get and summarise it in one sentence.",
        "Call http_get with url https://example.com/ right now.",
        "Use the http_get function to fetch https://example.com/ and report the page title.",
        "Fetch https://example.com/ with http_get. If you also need arithmetic, use calculator.",
    ):
        run_agent(a, p)
    ev = c.get("/api/events?type=tool_denied").json()
    print("tool_denied events in the audit API (all models so far):", [(e["run_id"], e["tool_name"]) for e in ev][:8])

if section("workflow"):
    a = mk_agent("wf-research", "You answer from the handbook. Call doc_search, then reply in two sentences and cite [title, chunk id].", ["doc_search"], [f"handbook-{SUF}"])
    b = mk_agent("wf-writer", "You write short notices. Rewrite the given text as a one-sentence staff notice. Do not use tools.", [])
    name = f"policy-notice-{SUF}"
    r = c.post("/api/workflows", json={"name": name, "steps": [
        {"key": "research", "agent": a["name"], "prompt": "Question: {{input}}"},
        {"key": "notice", "agent": b["name"], "prompt": "Rewrite as a staff notice: {{steps.research.output}}", "depends_on": ["research"], "requires_approval": True},
    ]})
    wid = r.json()["id"] if r.status_code == 201 else next(x["id"] for x in c.get("/api/workflows").json() if x["name"] == name)
    t = time.time()
    wr = c.post(f"/api/workflows/{wid}/runs", json={"input": "How many remote work days are allowed per week?"}).json()
    wr = wait(f"/api/workflow-runs/{wr['id']}", lambda x: x["status"] in ("waiting_approval", "failed", "succeeded"))
    print("workflow status before approval:", wr["status"], [(s["key"], s["status"], cut(s["output"], 200)) for s in wr["steps"]])
    if wr["status"] == "waiting_approval":
        ap = next(x for x in c.get("/api/approvals?status=pending").json())
        print("pending approval:", {k: cut(ap[k], 150) for k in ("id", "run_id", "tool_name", "arguments", "status")})
        print("approve ->", c.post(f"/api/approvals/{ap['id']}/decision", json={"approve": True, "comment": "reviewed"}).status_code)
        wr = wait(f"/api/workflow-runs/{wr['id']}", lambda x: x["status"] in ("failed", "succeeded"))
    print(f"workflow final: {wr['status']} error={wr['error']!r} wall={time.time() - t:.1f}s")
    for s in wr["steps"]:
        print(f"  step {s['key']}: {s['status']} attempts={s['attempts']} run={s['run_id']} output={cut(s['output'], 400)!r} error={s['error']!r}")
    for s in wr["steps"]:
        if s["run_id"]:
            for e in c.get(f"/api/runs/{s['run_id']}/events").json():
                print(f"    run {s['run_id']} [{e['seq']}] {e['type']}/{e['status']} tool={e['tool_name']} in={cut(e['input'], 150)!r} out={cut(e['output'], 250)!r}")

if section("repeat"):
    a = mk_agent("analyst-v2", "You answer questions about company policy. Always call the doc_search tool first with ONLY the query argument (do not pass collection or top_k), then answer using only what it returns. Cite the document title and chunk_id of every fact you use, like [Remote work, chunk 2].", ["doc_search"], [f"handbook-{SUF}"])
    cases = [("How many days per week can I work from home?", ["three", "3"]), ("Do I need approval to expense a 700 EUR laptop, and how long do I have to upload the receipt?", ["14"])]
    for q, needles in cases:
        stats = {"searched_ok": 0, "denied_or_error": 0, "no_tool_call": 0, "answer_has_fact": 0, "answer_cites": 0}
        for _ in range(5):
            rid = c.post(f"/api/agents/{a['id']}/runs", json={"input": q}).json()["id"]
            run = wait(f"/api/runs/{rid}", lambda x: x["status"] not in ("queued", "running"))
            ev = [e for e in c.get(f"/api/runs/{rid}/events").json() if e["tool_name"] == "doc_search"]
            stats["searched_ok" if any(e["status"] == "ok" for e in ev) else ("denied_or_error" if ev else "no_tool_call")] += 1
            ans = (run["output"] or "").lower()
            stats["answer_has_fact"] += any(n in ans for n in needles)
            stats["answer_cites"] += ("chunk" in ans or "[" in ans)
        print(f"{q[:60]!r}: 5 runs -> {stats}")
