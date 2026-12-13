"""Drives the dashboard in headless Chromium (Playwright): sign in, approve one pending tool call and reject another through the UI,
open an execution log, take screenshots, and verify the outcome through the API. Needs a stack with ENABLE_TEST_PROVIDER=true.
Usage: python scripts/ui_check.py http://localhost:8000 ADMIN_EMAIL ADMIN_PASSWORD OUT_DIR"""

import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE, EMAIL, PW, OUT = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4])
OUT.mkdir(parents=True, exist_ok=True)
api = httpx.Client(base_url=BASE, timeout=30)
tok = api.post("/api/auth/login", json={"email": EMAIL, "password": PW}).json()["access_token"]
api.headers["Authorization"] = f"Bearer {tok}"

api.patch("/api/tools/calculator", json={"requires_approval": True})
agent = next(a for a in api.get("/api/agents").json() if a["name"] == "web")
runs = [api.post(f"/api/agents/{agent['id']}/runs", json={"input": f'CALL calculator {{"expression": "{e}"}}'}).json()["id"] for e in ("21*2", "100-1")]
t = time.time()
while len(api.get("/api/approvals?status=pending").json()) < 2 and time.time() - t < 30:
    time.sleep(0.3)

errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 1360, "height": 1500})
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/")
    page.fill("#email", EMAIL)
    page.fill("#password", PW)
    page.click("#go")
    page.wait_for_selector("#c-pending")
    page.wait_for_selector("button.approve")
    print("pending approval rows visible:", page.locator("button.approve").count())
    page.screenshot(path=str(OUT / "01-dashboard-pending-approvals.png"), full_page=True)
    page.locator("button.approve").first.click()  # the newest approval is listed first
    page.wait_for_function("document.querySelectorAll('button.approve').length === 1", timeout=15000)
    page.locator("button.reject").first.click()
    page.wait_for_function("document.querySelectorAll('button.approve').length === 0", timeout=15000)
    page.wait_for_function("document.querySelector('#c-pending .n').textContent === '0'", timeout=15000)
    page.locator("#runs tr.click").first.click()
    page.wait_for_selector("#detail:not([hidden]) table")
    page.screenshot(path=str(OUT / "02-dashboard-after-decisions-and-log.png"), full_page=True)
    b.close()

for rid in runs:
    r = api.get(f"/api/runs/{rid}").json()
    print(f"run {rid}: status={r['status']} output={r['output']!r} error={r['error']!r}")
print("approvals:", [(a["id"], a["status"]) for a in api.get("/api/approvals").json()[:2]])
print("browser console/page errors:", errors or "none")
api.patch("/api/tools/calculator", json={"requires_approval": False})
assert {api.get(f"/api/runs/{r}").json()["status"] for r in runs} == {"succeeded", "rejected"}
assert not errors
print("UI CHECK OK")
