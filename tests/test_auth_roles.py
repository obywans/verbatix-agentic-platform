from tests.conftest import make_user, new_agent


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_product_name_in_openapi_and_ui(client):
    assert client.get("/openapi.json").json()["info"]["title"] == "Verbatix Agentic Platform"
    assert "<title>Verbatix Agentic Platform</title>" in client.get("/").text


def test_login_and_me(client):
    admin = make_user("admin", "boss@example.com")
    assert client.get("/api/auth/me", headers=admin).json()["role"] == "admin"
    r = client.post("/api/auth/login", json={"email": "boss@example.com", "password": "correct-horse-battery"})
    assert r.status_code == 200 and r.json()["role"] == "admin"
    tok = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=tok).status_code == 200


def test_bad_credentials_and_tokens_are_401(client):
    make_user("admin", "boss@example.com")
    assert client.post("/api/auth/login", json={"email": "boss@example.com", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"}).status_code == 401
    assert client.get("/api/agents").status_code == 401
    assert client.get("/api/agents", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_role_matrix(client, admin, operator, approver, viewer):
    agent = new_agent(client, operator)
    # viewer can read, not write
    assert client.get("/api/agents", headers=viewer).status_code == 200
    assert client.post("/api/agents", json={}, headers=viewer).status_code == 403
    assert client.post(f"/api/agents/{agent['id']}/runs", json={"input": "x"}, headers=viewer).status_code == 403
    # approver can read but not operate
    assert client.post(f"/api/agents/{agent['id']}/runs", json={"input": "x"}, headers=approver).status_code == 403
    # operator cannot administer
    assert client.post("/api/users", json={"email": "n@example.com", "password": "long-enough-pass", "role": "viewer"}, headers=operator).status_code == 403
    assert client.patch("/api/tools/calculator", json={"requires_approval": True}, headers=operator).status_code == 403
    assert client.delete(f"/api/agents/{agent['id']}", headers=operator).status_code == 403
    # operator cannot decide approvals
    assert client.post("/api/approvals/1/decision", json={"approve": True}, headers=operator).status_code == 403
    # admin can create users; duplicate is 409; short password is 422
    ok = {"email": "n@example.com", "password": "long-enough-pass", "role": "viewer"}
    assert client.post("/api/users", json=ok, headers=admin).status_code == 201
    assert client.post("/api/users", json=ok, headers=admin).status_code == 409
    assert client.post("/api/users", json={**ok, "email": "m@example.com", "password": "short"}, headers=admin).status_code == 422


def test_not_found_and_validation(client, operator):
    assert client.get("/api/agents/999", headers=operator).status_code == 404
    assert client.get("/api/runs/999", headers=operator).status_code == 404
    bad = {"name": "x", "instructions": "i", "provider": "nope", "model": "m"}
    assert client.post("/api/agents", json=bad, headers=operator).status_code == 422
    assert client.post("/api/agents", json={**bad, "provider": "test", "allowed_tools": ["ghost"]}, headers=operator).status_code == 422
    assert client.post("/api/agents", json={**bad, "provider": "test", "allowed_collections": ["ghost"]}, headers=operator).status_code == 422
    assert client.post("/api/agents", json={**bad, "provider": "test", "max_steps": 0}, headers=operator).status_code == 422
    new_agent(client, operator, name="dup")
    r = client.post("/api/agents", json={**bad, "name": "dup", "provider": "test"}, headers=operator)
    assert r.status_code == 409
