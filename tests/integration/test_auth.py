from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from sqlalchemy import text

from apps.api.main import create_app

AUTH = "/api/auth/"
MEMBERS = "/api/members"
SIM = "/api/simulation/Users"
GUEST = dict(OWNER, username="guest")


def test_login_logout(client):
    token = client.cookies["sentinel"]
    assert client.post(AUTH + "logout").status_code == 204
    assert client.get("/api/overview").status_code == 401
    assert not client.app.state.store.identity(token)
    assert client.post(AUTH + "login", json=GUEST).status_code == 401
    assert (
        client.post(AUTH + "login", json=dict(OWNER, password="bad-password-123")).status_code
        == 401
    )
    login = client.post(AUTH + "login", json=OWNER)
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "samesite=strict" in login.headers["set-cookie"].lower()
    assert login.json()["role"] == "admin"
    assert client.cookies["sentinel"] != token
    with client.app.state.store.engine.begin() as db:
        assert db.scalar(text("SELECT password_hash FROM accounts")).startswith("$argon2id$")
        assert db.scalar(text("SELECT digest FROM sessions")) != client.cookies["sentinel"]
        db.execute(text("UPDATE sessions SET expires=0"))
    assert client.get(AUTH + "me").status_code == 401


def test_validation_and_csrf(client):
    assert TestClient(client.app).post(AUTH + "signup", json=GUEST).status_code == 403
    assert client.post(AUTH + "logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(AUTH + "signup", json=dict(OWNER, username="OWNER")).status_code == 409
    for extra in ({"role": "admin"}, {"tenant": "other"}, {"password": "short"}):
        response = client.post(AUTH + "signup", json={**GUEST, **extra})
        assert response.status_code == 422
        assert GUEST["password"] not in response.text


def test_roles_and_isolation(client):
    other = TestClient(client.app, headers=HEADERS)
    other.post(AUTH + "signup", json=dict(OWNER, username="other"))
    guest = TestClient(client.app, headers=HEADERS)
    assert guest.put(SIM, json={"fault": True}).status_code == 401
    assert client.post(MEMBERS, json=dict(GUEST, role="admin")).status_code == 422
    assert client.post(MEMBERS, json=dict(GUEST, role="viewer")).status_code == 201
    uid = guest.post(AUTH + "login", json=GUEST).json()["id"]
    path = MEMBERS + "/" + uid
    assert guest.get("/api/overview").status_code == 200
    assert guest.get(MEMBERS).status_code == 403
    assert guest.patch(path, json={"role": "operator"}).status_code == 403
    assert guest.put(SIM, json={"fault": True}).status_code == 403
    assert other.patch(path, json={"role": "operator"}).status_code == 404
    assert len(other.get(MEMBERS).json()) == 1
    assert client.patch(path, json={"role": "operator"}).status_code == 200
    assert guest.put(SIM, json={"fault": True}).status_code == 200
    assert guest.post(MEMBERS, json=dict(GUEST, role="viewer")).status_code == 403
    assert client.get("/api/overview").json()["incidents"]
    assert not other.get("/api/overview").json()["incidents"]
    assert guest.put(SIM, json={"fault": False}).status_code == 200
    assert client.patch(path, json={"role": "viewer"}).status_code == 200
    assert guest.put(SIM, json={"fault": True}).status_code == 403


def test_restart(client, settings):
    client.put(SIM, json={"fault": True})
    app = create_app(settings)
    with TestClient(app, headers=HEADERS) as fresh:
        assert fresh.post(AUTH + "login", json=OWNER).status_code == 200
        assert fresh.get("/api/overview").json()["incidents"][0]["service"] == "Users"
    app.state.store.engine.dispose()
