import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from release_example import release
from test_alerts import TOKEN, fine, log, send

from apps.api import main
from apps.api.main import create_app
from services.releases import Releases


@pytest.fixture
def releases(tmp_path):
    store = Releases(tmp_path / "releases")
    for votes in ((4, 1), (1, 4)):
        store.publish(*release(votes))
        store.use(release(votes)[1].version)
    return store


def start(settings, folder):
    values = settings.model_dump() | {"ingest_token": TOKEN, "models": folder}
    return create_app(main.Settings(**values))


@pytest.fixture
def api(settings, releases):
    app = start(settings, releases.folder)
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


def test_a_rollback_needs_a_restart(api, settings, releases):
    older, newer = release((4, 1))[1].version, release((1, 4))[1].version
    now = api.get("/api/models").json()
    assert (now["running"], now["restart_needed"], now["role"]) == (newer, False, "observation")
    assert {row["version"] for row in now["versions"]} == {older, newer}
    assert "reference" not in now["versions"][0]
    releases.rollback()
    waiting = api.get("/api/models").json()
    assert (waiting["running"], waiting["restart_needed"]) == (newer, True)
    app = start(settings, releases.folder)
    with TestClient(app, headers=HEADERS) as client:
        client.post("/api/auth/login", json=OWNER)
        again = client.get("/api/models").json()
        assert (again["running"], again["restart_needed"]) == (older, False)
        send(client, log(api, 5))
        (alert,) = client.get("/api/alerts").json()["alerts"]
        assert alert["observed_method"] == older
    app.state.store.engine.dispose()


def test_drift_is_judged_per_workspace(api):
    assert api.get("/api/models/drift").json()["status"] == "unknown"
    slower = {"attributes": {"duration_ms": 300}}
    send(api, *(fine(api, 30, **slower) for _ in range(25)))
    report = api.get("/api/models/drift").json()
    assert (report["status"], report["logs"], report["hours"]) == ("drift", 25, 24)
    (users,) = [row for row in report["checks"] if row["service"] == "Users"]
    assert users["after_ms"] == 300 and users["status"] == "drift"
    # Logs from another day are not part of it.
    send(api, *(fine(api, 2 * 86400, **slower) for _ in range(5)))
    assert api.get("/api/models/drift").json()["logs"] == 25
    with TestClient(api.app, headers=HEADERS) as other:
        for path in ("/api/models", "/api/models/drift"):
            assert other.get(path).status_code == 401
        other.post("/api/auth/signup", json=OWNER | {"username": "stranger"})
        assert other.get("/api/models/drift").json()["logs"] == 0


def test_the_application_runs_without_a_usable_model(settings, releases):
    broken = releases.folder / releases.selected() / "model.json"
    broken.write_text("{}")
    for folder in (releases.folder, None):
        app = start(settings, folder)
        with TestClient(app, headers=HEADERS) as client:
            client.post("/api/auth/signup", json=OWNER | {"username": f"user{folder is None}"})
            assert len(client.get("/api/inference").json()["methods"]) == 1
            assert client.get("/api/models").json()["running"] is None
            drift = client.get("/api/models/drift").json()
            assert (drift["status"], drift["version"]) == ("unknown", None)
        app.state.store.engine.dispose()


def test_an_unreadable_selection_is_not_an_error(api, releases):
    releases.pointer.write_text("not json")
    answer = api.get("/api/models")
    assert answer.status_code == 200 and answer.json()["restart_needed"] is False
