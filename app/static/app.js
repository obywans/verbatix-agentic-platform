const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token"), role = null, selectedRun = null;

// All DOM is built with textContent, never innerHTML, so agent/tool output cannot inject markup.
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k === "class" ? (e.className = v) : k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const pill = (s) => el("span", { class: "pill " + s }, s);
const clip = (s, n = 300) => (s && s.length > n ? s.slice(0, n) + "..." : s || "");
function table(heads, rows, onclick) {
  if (!rows.length) return el("div", { class: "l", style: "color:var(--mut)" }, "nothing yet");
  return el("table", {}, el("thead", {}, el("tr", {}, heads.map((h) => el("th", {}, h)))),
    el("tbody", {}, rows.map((r) => el("tr", onclick ? { class: "click", onclick: () => onclick(r) } : {}, r.cells.map((c) => el("td", {}, c))))));
}
async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) } });
  if (r.status === 401 && path !== "/api/auth/login") { logout(); throw new Error("session expired"); }
  const body = r.status === 204 ? null : await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body));
  return body;
}
function logout() { sessionStorage.removeItem("token"); token = null; show(); }
function show() { $("login").hidden = !!token; $("app").hidden = !token; if (token) refresh(); }

$("go").onclick = async () => {
  try {
    const r = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email: $("email").value, password: $("password").value }) });
    token = r.access_token; sessionStorage.setItem("token", token); show();
  } catch (e) { $("loginmsg").textContent = e.message; }
};
$("logout").onclick = logout;

async function decide(id, approve) {
  try { await api("/api/approvals/" + id + "/decision", { method: "POST", body: JSON.stringify({ approve }) }); } catch (e) { alert(e.message); }
  refresh();
}

async function refresh() {
  if (!token) return;
  try {
    const [me, m, runs, appr, agents] = await Promise.all([api("/api/auth/me"), api("/api/metrics"), api("/api/runs?limit=15"), api("/api/approvals?status=pending"), api("/api/agents")]);
    role = me.role; $("who").textContent = me.email + " (" + me.role + ")";
    const st = m.runs_by_status, canApprove = role === "admin" || role === "approver", canRun = role === "admin" || role === "operator";
    const card = (n, l, id) => el("div", { class: "card", id }, el("div", { class: "n" }, n), el("div", { class: "l" }, l));
    $("cards").replaceChildren(card(m.runs_total, "runs", "c-total"), card(st.succeeded || 0, "succeeded", "c-ok"), card(st.failed || 0, "failed"), card(m.pending_approvals, "awaiting approval", "c-pending"),
      card(m.denied_calls, "denied tool calls", "c-denied"), card(m.avg_run_latency_ms ?? "-", "avg run latency ms"), card(m.tokens_in + " / " + m.tokens_out, "tokens in / out"));
    $("approvals").replaceChildren(table(["#", "run", "tool", "arguments", ""], appr.map((a) => ({ cells: [a.id, a.run_id, a.tool_name, clip(JSON.stringify(a.arguments), 120),
      canApprove ? el("span", {}, el("button", { class: "approve", onclick: () => decide(a.id, true) }, "Approve"), " ", el("button", { class: "no reject", onclick: () => decide(a.id, false) }, "Reject")) : "approver role required"] }))));
    const names = Object.fromEntries(agents.map((a) => [a.id, a.name]));
    const sel = $("agentsel"), keep = sel.value;
    sel.replaceChildren(...agents.map((a) => el("option", { value: a.id }, a.name))); if (keep) sel.value = keep;
    $("runbtn").disabled = !canRun;
    $("runs").replaceChildren(table(["#", "agent", "status", "steps", "tokens", "latency ms", "output / error"], runs.map((r) => ({ id: r.id, cells: [r.id, names[r.agent_id] || r.agent_id, pill(r.status), r.steps_taken,
      r.tokens_in + r.tokens_out, Math.round(r.active_seconds * 1000), clip(r.output || r.error, 140)] })), (r) => openRun(r.id)));
    $("evals").replaceChildren(table(["#", "agent", "success", "passed", "avg ms", "tokens"], m.latest_evals.map((e) => ({ cells: [e.id, e.agent, e.success_rate == null ? "-" : Math.round(e.success_rate * 100) + "%", e.passed + "/" + e.total, Math.round(e.avg_latency_ms || 0), e.total_tokens] }))));
    $("tools").replaceChildren(table(["tool", "status", "calls"], m.tool_calls.map((t) => ({ cells: [t.tool, pill(t.status), t.count] }))));
    if (selectedRun) openRun(selectedRun, true);
  } catch (e) { console.error(e); }
}
async function openRun(id, quiet) {
  selectedRun = id;
  const ev = await api("/api/runs/" + id + "/events");
  $("detail").hidden = false; $("detailtitle").textContent = "Execution log of run #" + id;
  $("events").replaceChildren(table(["seq", "type", "tool", "status", "input", "output", "ms", "tokens"], ev.map((e) => ({ cells: [e.seq, e.type, e.tool_name || "", pill(e.status), el("pre", {}, clip(e.input, 400)), el("pre", {}, clip(e.output, 600)), e.latency_ms == null ? "" : Math.round(e.latency_ms), e.tokens_in == null ? "" : e.tokens_in + "/" + e.tokens_out] }))));
  if (!quiet) $("detail").scrollIntoView();
}
$("runbtn").onclick = async () => {
  $("runmsg").textContent = "";
  try { await api("/api/agents/" + $("agentsel").value + "/runs", { method: "POST", body: JSON.stringify({ input: $("runinput").value }) }); $("runinput").value = ""; refresh(); }
  catch (e) { $("runmsg").textContent = e.message; }
};
show(); setInterval(refresh, 4000);
