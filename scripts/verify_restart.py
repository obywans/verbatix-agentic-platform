"""Crash recovery check against a RUNNING docker compose stack (test provider; run from the repo root).
Usage: python scripts/verify_restart.py http://localhost:8000 ADMIN_EMAIL ADMIN_PASSWORD graceful|kill
Starts a workflow whose first step sleeps 8 s, then stops the api container (SIGTERM via 'restart', or SIGKILL via 'kill'), and prints the state before and after."""

import subprocess
import sys
import time

import httpx

BASE, EMAIL, PW, MODE = sys.argv[1:5]
c = httpx.Client(base_url=BASE, timeout=60)
c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": EMAIL, "password": PW}).json()["access_token"]


def up():
    subprocess.run(["docker", "compose", "up", "-d", "--wait", "api"], check=True, capture_output=True)
    c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": EMAIL, "password": PW}).json()["access_token"]


def state(wid):
    w = c.get(f"/api/workflow-runs/{wid}").json()
    return w["status"], w["error"], [(s["key"], s["status"], s["attempts"], s["output"]) for s in w["steps"]]


agent = next(a for a in c.get("/api/agents").json() if a["provider"] == "test")
name = f"slow-{MODE}"
steps = [
    {"key": "slow", "agent": agent["name"], "prompt": "SLEEP 8\nSAY slow step finished"},
    {"key": "after", "agent": agent["name"], "prompt": "SAY after: {{steps.slow.output}}", "depends_on": ["slow"]},
]
wid = c.post("/api/workflows", json={"name": name, "steps": steps}).json()["id"]
wr = c.post(f"/api/workflows/{wid}/runs", json={"input": "go"}).json()["id"]
time.sleep(2)
print("before:", state(wr))
subprocess.run(["docker", "compose", "restart" if MODE == "graceful" else "kill", "api"], check=True, capture_output=True)
up()
time.sleep(1)
print(f"after {MODE}:", state(wr))
if state(wr)[0] == "failed":
    print("resume ->", c.post(f"/api/workflow-runs/{wr}/resume").status_code)
    while state(wr)[0] in ("running", "waiting_approval"):
        time.sleep(1)
    print("final:", state(wr))
