import logging
import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from release_example import release
from test_demo import Demo

from apps.api import main
from apps.api.main import create_app
from services.alerts import AlertStore
from services.faults import FAULTS
from services.inference import Analyst
from services.log_shipper import LogShipper
from services.monitor import SERVICES
from services.releases import Releases

TOKEN = "testing-only-ingestion-token-0123456789"
SLOW = {"duration_ms": 1820, "cpu_ms": 0, "database_ms": 33, "memory_mb": 0}


@pytest.fixture
def api(settings):
    app = create_app(main.Settings(**(settings.model_dump() | {"ingest_token": TOKEN})))
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


def log(api, ago=0.0, **changes):
    """A slow piece of work, some seconds ago."""
    return {
        "id": uuid4().hex,
        "workspace": api.workspace,
        "service": "Users",
        "level": "warning",
        "message": "work exceeded its time budget",
        "time": datetime.fromtimestamp(time.time() - ago, UTC).isoformat(),
        "attributes": SLOW,
    } | changes


def fine(api, ago=0.0, **changes):
    values = {
        "level": "info",
        "message": "work completed",
        "attributes": SLOW | {"duration_ms": 80},
    }
    return log(api, ago, **(values | changes))


def failed(api, ago=0.0, **changes):
    values = {"level": "error", "message": "connection to dependency failed"}
    return log(api, ago, **(values | changes))


def send(api, *entries):
    headers = {"Authorization": "Bearer " + TOKEN}
    sent = api.post("/ingest/logs", json={"entries": list(entries)}, headers=headers)
    assert sent.status_code == 202


def alerts(client, **params):
    return client.get("/api/alerts", params=params).json()["alerts"]


def test_one_problem_is_one_alert_until_recovery(api):
    send(api, fine(api, 60))
    assert alerts(api) == []
    send(api, log(api, 50), log(api, 49))
    send(api, log(api, 40))
    (alert,) = alerts(api)
    assert (alert["count"], alert["symptom"], alert["cause"]) == (3, "latency", "latency")
    assert alert["resolved"] is None and alert["method"] == "rules-1"
    assert alert["reason"] == "Took 1820 ms, limit 500 ms"
    send(api, fine(api, 30))
    (closed,) = alerts(api)
    assert closed["resolved"] > closed["last_at"] and closed["resolved_by"] is None
    assert alerts(api, only_open=True) == []
    send(api, log(api, 20))
    assert [a["resolved"] is None for a in alerts(api)] == [True, False]


def test_symptoms_and_services_have_their_own_alerts(api):
    send(api, log(api, 20), failed(api, 19), log(api, 18, service="Payments"))
    assert {(a["service"], a["cause"]) for a in alerts(api)} == {
        ("Users", "latency"),
        ("Users", "connection"),
        ("Payments", "latency"),
    }
    send(api, fine(api, 10))
    (left,) = alerts(api, only_open=True)
    assert left["service"] == "Payments"


def test_order_of_arrival_does_not_matter(api):
    # The recovery arrives first, then the problem before it.
    send(api, fine(api, 10))
    send(api, log(api, 20))
    (alert,) = alerts(api)
    assert alert["resolved"]
    # Another late log belongs to the same, closed alert.
    send(api, log(api, 25))
    (same,) = alerts(api)
    assert same["count"] == 2 and same["first_at"] < alert["first_at"]


def test_two_problems_in_one_batch_are_two_alerts(api):
    send(
        api,
        fine(api, 5),
        failed(api, 10, message="unhandled error"),
        fine(api, 15),
        failed(api, 20),
    )
    second, first = alerts(api)
    assert (first["cause"], second["cause"]) == ("connection", "error")
    assert first["count"] == second["count"] == 1
    assert first["resolved"] < second["first_at"] < second["resolved"]


def test_repeated_old_and_future_logs_raise_nothing(api):
    first = log(api, 20)
    send(api, first)
    send(api, first)
    send(api, log(api, 3600, service="Payments"), log(api, -600, service="Authentication"))
    (alert,) = alerts(api)
    assert alert["count"] == 1
    # They are stored all the same.
    assert len(api.get("/api/logs").json()["logs"]) == 3
    # A healthy log from the future cannot hide a problem either.
    send(api, fine(api, -600))
    assert alerts(api, only_open=True)


def test_roles_and_isolation(api):
    send(api, log(api, 20))
    number = alerts(api)[0]["id"]
    viewer = OWNER | {"username": "reader", "role": "viewer"}
    assert api.post("/api/members", json=viewer).status_code == 201
    with TestClient(api.app, headers=HEADERS) as client:
        assert client.get("/api/alerts").status_code == 401
        client.post("/api/auth/login", json=OWNER | {"username": "reader"})
        assert len(alerts(client)) == 1
        for action in ("acknowledge", "resolve"):
            assert client.post(f"/api/alerts/{number}/{action}").status_code == 403
    with TestClient(api.app, headers=HEADERS) as other:
        other.post("/api/auth/signup", json=OWNER | {"username": "stranger"})
        assert alerts(other) == []
        for action in ("acknowledge", "resolve"):
            assert other.post(f"/api/alerts/{number}/{action}").status_code == 404
    assert alerts(api)[0]["acknowledged"] is None


def test_acknowledge_and_close(api):
    send(api, log(api, 20))
    number = alerts(api)[0]["id"]
    path = f"/api/alerts/{number}"
    assert api.post(path + "/acknowledge").status_code == 204
    seen = alerts(api)[0]
    assert seen["acknowledged_by"] == "owner" and seen["resolved"] is None
    assert api.post(path + "/acknowledge").status_code == 204
    assert alerts(api)[0] == seen
    assert api.post(path + "/resolve").status_code == 204
    assert alerts(api)[0]["resolved_by"] == "owner"
    assert api.post(path + "/resolve").status_code == 404
    assert api.post("/api/alerts/0/resolve").status_code == 422
    # The problem continues, so it is reported again.
    send(api, log(api, -1))
    assert len(alerts(api, only_open=True)) == 1


def test_a_failing_alert_keeps_nothing_half_done(api, monkeypatch):
    entry = log(api, 20)
    with monkeypatch.context() as patch:
        patch.setattr(AlertStore, "_recover", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            send(api, entry)
    assert api.get("/api/logs").json()["logs"] == [] and alerts(api) == []
    send(api, entry)
    assert len(alerts(api)) == 1


def test_closed_alerts_are_limited(api):
    small = AlertStore(api.app.state.store.engine, Analyst(500), retained=2)
    api.app.state.logs.observe = small.observe
    for ago in range(100, 20, -20):
        send(api, log(api, ago), fine(api, ago - 5))
    send(api, log(api, 1))
    assert [a["resolved"] is None for a in alerts(api)] == [True, False]


def test_alerts_survive_a_restart(api):
    send(api, log(api, 20))
    before = alerts(api)
    again = AlertStore(api.app.state.store.engine, Analyst(500))
    assert again.recent(api.workspace, 10) == before


def test_judging_a_log_stores_nothing(api):
    body = {"level": "warning", "message": "slow", "attributes": SLOW | {"cpu_ms": 900}}
    result = api.post("/api/inference", json=body).json()
    assert result == {
        "anomaly": True,
        "symptom": "latency",
        "cause": "cpu",
        "reason": "Took 1820 ms, limit 500 ms",
        "method": "rules-1",
        "observation": None,
    }
    assert alerts(api) == [] and api.get("/api/logs").json()["logs"] == []
    for wrong in ({"level": "loud"}, {"message": ""}, {"extra": 1}, {"attributes": {"a": [1]}}):
        assert api.post("/api/inference", json=body | wrong).status_code == 422
    huge = body | {"attributes": {"duration_ms": 1e300}}
    assert api.post("/api/inference", json=huge).json()["anomaly"] is False
    assert [m["role"] for m in api.get("/api/inference").json()["methods"]] == ["active"]
    with TestClient(api.app, headers=HEADERS) as nobody:
        assert nobody.get("/api/inference").status_code == 401
        assert nobody.post("/api/inference", json=body).status_code == 401


@pytest.fixture
def live(settings, tmp_path):
    """A real demo service whose real log sender delivers to the API."""
    releases = Releases(tmp_path / "releases")
    releases.publish(*release())
    releases.use(release()[1].version)
    demo = Demo("Users")
    urls = {name: "http://127.0.0.1:9" for name in SERVICES} | {"Users": demo.url}
    extra = {"ingest_token": TOKEN, "demo_urls": urls, "models": releases.folder}
    app = create_app(main.Settings(**(settings.model_dump() | extra)))
    ship = LogShipper("http://testserver", TOKEN, "Users", interval=60)
    ship.http.close()
    ship.http = TestClient(app, headers=HEADERS | {"Authorization": "Bearer " + TOKEN})
    logger = logging.getLogger("sentinel")
    level = logger.level
    logger.addHandler(ship)
    logger.setLevel(logging.INFO)
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        yield client, ship
    logger.removeHandler(ship)
    logger.setLevel(level)
    ship.close()
    demo.stop()
    app.state.store.engine.dispose()


def test_every_fault_raises_an_alert_with_its_cause(live):
    client, ship = live
    for cause in FAULTS:
        assert client.put("/api/simulation/Users", json={"fault": cause}).status_code == 200
        ship.flush()
        (alert,) = alerts(client, only_open=True)
        assert alert["cause"] == cause
        # The model is always wrong or right by chance here, and changes nothing.
        assert (alert["observed_cause"], alert["observed_confidence"]) == ("cpu", 0.8)
        incident = client.get("/api/overview").json()["incidents"][0]["id"]
        found = client.get(f"/api/incidents/{incident}/analysis").json()
        assert found["cause"] == cause and found["evidence"]["at"] == alert["last_at"]
        assert found["observation"]["cause"] == "cpu"
        assert client.put("/api/simulation/Users", json={"fault": False}).status_code == 200
        ship.flush()
        assert alerts(client, only_open=True) == []
        # A closed incident can still be explained.
        again = client.get(f"/api/incidents/{incident}/analysis").json()
        assert again["cause"] == cause
    with TestClient(client.app, headers=HEADERS) as other:
        assert other.get(f"/api/incidents/{incident}/analysis").status_code == 401
        other.post("/api/auth/signup", json=OWNER | {"username": "stranger"})
        assert other.get(f"/api/incidents/{incident}/analysis").status_code == 404


def test_an_incident_without_logs_is_not_guessed(api):
    assert api.put("/api/simulation/Users", json={"fault": "cpu"}).status_code == 200
    number = api.get("/api/overview").json()["incidents"][0]["id"]
    found = api.get(f"/api/incidents/{number}/analysis").json()
    assert (found["cause"], found["evidence"]) == (None, None)
    assert found["reason"] == "No logs show the problem"
