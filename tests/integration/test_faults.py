"""Every fault gives real symptoms, and its name stays out of everything a model can read."""

import json
import logging
from typing import get_args

import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_demo import SIM, Demo

from apps.api.main import create_app
from demo.service import create_service
from services.faults import FAILING_FAULTS, FAULTS, SLOW_FAULTS, Fault
from services.monitor import Monitor

CAUSES = "/api/incident-causes"
WORK = {"X-Workspace": "test"}


def test_every_fault_has_a_defined_effect():
    assert set(get_args(Fault)) == set(SLOW_FAULTS) | set(FAILING_FAULTS)
    # The incident threshold can be configured up to 1500 ms.
    assert min(SLOW_FAULTS.values()) > 1500


@pytest.fixture
def work(caplog):
    """Inject a fault, do one unit of work, and return the answer with its log."""
    client = TestClient(create_service("Users"))

    def run(kind):
        assert client.put("/fault", json={"fault": kind}, headers=WORK).status_code == 200
        caplog.clear()
        with caplog.at_level(logging.INFO, "sentinel"):
            response = client.get("/work", headers=WORK)
        (row,) = [r for r in caplog.records if getattr(r, "workspace", None)]
        return response, row

    return run


@pytest.mark.parametrize(
    ("kind", "status", "message"),
    [
        (False, 200, "work completed"),
        ("latency", 200, "work exceeded its time budget"),
        ("cpu", 200, "work exceeded its time budget"),
        ("memory", 200, "work exceeded its time budget"),
        ("database", 200, "work exceeded its time budget"),
        ("connection", 503, "connection to dependency failed"),
        ("error", 500, "unhandled error while processing work"),
    ],
)
def test_symptoms(work, kind, status, message):
    response, row = work(kind)
    fields = row.fields
    assert response.status_code == status
    assert row.getMessage() == message
    if kind in SLOW_FAULTS:
        assert fields["duration_ms"] >= SLOW_FAULTS[kind] - 50
    # Only the matching resource stands out.
    assert (fields["cpu_ms"] > 300) == (kind == "cpu")
    assert (fields["memory_mb"] >= 64) == (kind == "memory")
    assert (fields["database_ms"] > 1000) == (kind == "database")
    assert ("error" in fields) == (kind in FAILING_FAULTS)


@pytest.fixture
def client(settings):
    """The API without demo services, so faults are instant."""
    app = create_app(settings)
    with TestClient(app, headers=HEADERS) as c:
        assert c.post("/api/auth/signup", json=OWNER).status_code == 201
        yield c
    app.state.store.engine.dispose()


def test_incidents_are_labelled(client):
    for kind in FAULTS:
        body = client.put(SIM + "Users", json={"fault": kind}).json()
        expected = "errors" if kind in FAILING_FAULTS else "latency"
        assert body["incidents"][0]["symptom"] == expected
        assert body["incidents"][0]["resolved"] is None
        assert next(s for s in body["services"] if s["name"] == "Users")["fault"] is True
        # The overview shows symptoms, not the answer.
        assert "cause" not in json.dumps(body)
        client.put(SIM + "Users", json={"fault": False})
    rows = client.get(CAUSES).json()["incidents"]
    assert [row["cause"] for row in rows] == list(reversed(FAULTS))
    assert all(row["resolved"] for row in rows)
    assert len(client.get(CAUSES, params={"limit": 2}).json()["incidents"]) == 2


def test_an_open_incident_keeps_its_cause(client):
    client.put(SIM + "Users", json={"fault": "cpu"})
    response = client.put(SIM + "Users", json={"fault": "memory"})
    assert response.status_code == 409
    assert client.put(SIM + "Users", json={"fault": "cpu"}).status_code == 200
    assert client.put(SIM + "Payments", json={"fault": "memory"}).status_code == 200
    rows = client.get(CAUSES).json()["incidents"]
    assert [(row["service"], row["cause"]) for row in rows] == [
        ("Payments", "memory"),
        ("Users", "cpu"),
    ]


def test_invalid_faults(client):
    for bad in ("CPU", "disk", "", 1, None, ["cpu"]):
        assert client.put(SIM + "Users", json={"fault": bad}).status_code == 422
    assert client.put(SIM + "Users", json={"fault": "cpu", "x": 1}).status_code == 422
    for bad in (0, 1001):
        assert client.get(CAUSES, params={"limit": bad}).status_code == 422
    assert not client.get(CAUSES).json()["incidents"]


def test_causes_are_for_admins_of_the_workspace(client):
    client.put(SIM + "Users", json={"fault": "database"})
    guest = dict(OWNER, username="guest")
    client.post("/api/members", json=guest | {"role": "operator"})
    member = TestClient(client.app, headers=HEADERS)
    assert member.get(CAUSES).status_code == 401
    member.post("/api/auth/login", json=guest)
    assert member.get(CAUSES).status_code == 403
    other = TestClient(client.app, headers=HEADERS)
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    assert not other.get(CAUSES).json()["incidents"]


def test_databases_from_before_causes_are_upgraded(client):
    client.put(SIM + "Users", json={"fault": True})
    store = client.app.state.store
    with store.engine.begin() as db:
        db.execute(text("ALTER TABLE tenant_incidents DROP COLUMN symptom"))
        db.execute(text("DROP TABLE incident_causes"))
    url = store.engine.url.render_as_string(hide_password=False)
    Monitor(None, 500, url).engine.dispose()
    incident = client.get("/api/overview").json()["incidents"][0]
    assert incident["symptom"] == "latency"
    # Its cause is unknown, so it is not used as a labelled example.
    assert not client.get(CAUSES).json()["incidents"]
    assert client.put(SIM + "Users", json={"fault": "cpu"}).status_code == 409
    assert client.put(SIM + "Users", json={"fault": False}).status_code == 200


@pytest.mark.parametrize("kind", ["connection", "error"])
def test_failing_work_opens_an_incident(settings, kind):
    demo = Demo("Users")
    urls = dict.fromkeys(("Payments", "Authentication"), "http://127.0.0.1:9") | {"Users": demo.url}
    app = create_app(settings.model_copy(update={"demo_urls": urls}))
    try:
        with TestClient(app, headers=HEADERS) as c:
            c.post("/api/auth/signup", json=OWNER)
            body = c.put(SIM + "Users", json={"fault": kind}).json()
            assert body["incidents"][0]["symptom"] == "errors"
            assert c.get(CAUSES).json()["incidents"][0]["cause"] == kind
            body = c.put(SIM + "Users", json={"fault": False}).json()
            assert body["incidents"][0]["resolved"] is not None
    finally:
        demo.stop()
        app.state.store.engine.dispose()
