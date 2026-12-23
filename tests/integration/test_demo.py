import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import uvicorn
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient

from apps.api.main import create_app
from demo.service import FAULT_MS, PROFILES, create_service
from services.demo_client import parse_urls
from services.monitor import SERVICES

SIM = "/api/simulation/"


class Demo:
    """One demo service on a real loopback socket."""

    def __init__(self, name: str, tracing=None):
        self.name = name
        self.tracing = tracing
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()

    def start(self):
        self.server = uvicorn.Server(
            uvicorn.Config(
                create_service(self.name, self.tracing),
                host="127.0.0.1",
                port=self.port,
                log_level="error",
            )
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "demo service did not start"
            time.sleep(0.02)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture
def demos():
    running = {name: Demo(name) for name in PROFILES}
    yield running
    for demo in running.values():
        demo.stop()


@pytest.fixture
def live(settings, demos):
    app = create_app(
        settings.model_copy(update={"demo_urls": {name: demo.url for name, demo in demos.items()}})
    )
    with TestClient(app, headers=HEADERS) as c:
        assert c.post("/api/auth/signup", json=OWNER).status_code == 201
        yield c
    app.state.store.engine.dispose()


def latency(body, name):
    return next(s["latency"] for s in body["services"] if s["name"] == name)


def test_measured_incident_and_recovery(live):
    assert live.get("/api/overview").json()["source"] == "measured"
    body = live.put(SIM + "Users", json={"fault": True}).json()
    assert latency(body, "Users") >= FAULT_MS - 20
    assert body["incidents"][0]["latency"] == latency(body, "Users")
    assert latency(body, "Payments") == SERVICES["Payments"]
    body = live.put(SIM + "Users", json={"fault": False}).json()
    assert PROFILES["Users"] - 20 <= latency(body, "Users") < 500
    assert len(body["incidents"]) == 1
    assert body["incidents"][0]["resolved"] is not None


def test_faults_are_isolated_by_workspace(live):
    other = TestClient(live.app, headers=HEADERS)
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    live.put(SIM + "Users", json={"fault": True})
    body = other.put(SIM + "Users", json={"fault": False}).json()
    assert latency(body, "Users") < 500
    assert not body["incidents"]
    assert live.get("/api/overview").json()["incidents"][0]["resolved"] is None


def test_unavailable_service_records_nothing(live, demos):
    live.put(SIM + "Payments", json={"fault": True})
    before = live.get("/api/overview").json()
    demos["Payments"].stop()
    response = live.put(SIM + "Payments", json={"fault": False})
    assert response.status_code == 502
    assert response.json() == {"detail": "Demo service Payments unavailable"}
    assert live.get("/api/overview").json() == before
    demos["Payments"].start()
    body = live.put(SIM + "Payments", json={"fault": False}).json()
    assert body["incidents"][0]["resolved"] is not None


def test_slow_probe_cannot_reopen_restored_service(live):
    with ThreadPoolExecutor(1) as pool:
        fault = pool.submit(live.put, SIM + "Users", json={"fault": True})
        time.sleep(0.5)
        restored = live.put(SIM + "Users", json={"fault": False}).json()
        assert fault.result().status_code == 200
    assert restored["incidents"][0]["resolved"] is not None
    assert live.get("/api/overview").json() == restored


def test_demo_service_validation():
    client = TestClient(create_service("Payments"))
    workspace = {"X-Workspace": "test"}
    assert client.get("/health/live").json()["service"] == "Payments"
    assert client.get("/work").status_code == 422
    assert client.get("/work", headers={"X-Workspace": "bad id"}).status_code == 422
    for body in ({"fault": "yes"}, {}, {"fault": True, "extra": 1}):
        assert client.put("/fault", json=body, headers=workspace).status_code == 422


def test_url_parsing():
    assert set(PROFILES) == set(SERVICES)
    good = "Payments=http://a:1/, Authentication=http://b:2,Users=http://c:3"
    assert parse_urls(good)["Payments"] == "http://a:1"
    for bad in (
        "Payments=http://a:1",
        good + ",Other=http://d:4",
        good + ",Users=http://e:5",
        good.replace("http://c:3", "file:///c"),
    ):
        with pytest.raises(ValueError):
            parse_urls(bad)
