"""Foundation checks with two real API processes sharing PostgreSQL and Redis."""

import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from conftest import HEADERS, OWNER, PG
from test_demo import SIM, Demo

from demo.service import PROFILES

REDIS = os.getenv("SENTINEL_TEST_REDIS_URL")
ROOT = Path(__file__).parents[2]
TOKEN = "foundation-test-token-0123456789abcdef"
pytestmark = [
    pytest.mark.skipif(not (PG and REDIS), reason="PostgreSQL and Redis are not configured"),
    pytest.mark.parametrize("settings", ["postgres"], indirect=True),
]


class Worker:
    """One API process on a real loopback socket."""

    def __init__(self, env: dict[str, str], log: Path):
        self.env = env
        self.log = log
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.launch()

    def launch(self):
        command = [sys.executable, "-m", "uvicorn", "apps.api.main:factory", "--factory"]
        with self.log.open("ab") as output:
            self.process = subprocess.Popen(  # noqa: S603 - fixed command
                [*command, "--host", "127.0.0.1", "--port", str(self.port)],
                cwd=ROOT,
                env=self.env,
                stdout=output,
                stderr=output,
            )

    def wait(self):
        # Imports alone can take a minute when memory is short. A crash still fails at once.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            assert self.process.poll() is None, self.log.read_text()
            try:
                if httpx.get(self.url + "/health/ready", timeout=5).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        pytest.fail("API did not become ready: " + self.log.read_text())

    def kill(self):
        self.process.kill()
        self.process.wait(10)

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, headers=HEADERS, timeout=20, trust_env=False)


@pytest.fixture
def workers(settings, tmp_path):
    demos = {name: Demo(name) for name in PROFILES}
    env = os.environ | {
        "SENTINEL_DATABASE_URL": settings.database_url.get_secret_value(),
        "SENTINEL_REDIS_URL": REDIS or "",
        "SENTINEL_DEMO_URLS": ",".join(f"{name}={demo.url}" for name, demo in demos.items()),
        "SENTINEL_INGEST_TOKEN": TOKEN,
    }
    running = []
    try:
        for number in range(2):
            running.append(Worker(env, tmp_path / f"api{number}.log"))
        for worker in running:
            worker.wait()
        yield running
    finally:
        for worker in running:
            worker.kill()
        for demo in demos.values():
            demo.stop()


def test_workspace_survives_across_processes_and_a_crash(workers):
    first, second = workers
    guest = {"username": "guest", "password": "testing-only-guest-password"}
    with first.client() as admin, second.client() as viewer, second.client() as other:
        assert admin.post("/api/auth/signup", json=OWNER).status_code == 201
        assert admin.post("/api/members", json={**guest, "role": "viewer"}).status_code == 201

        # The other process sees the account, its role and its workspace straight away.
        assert viewer.post("/api/auth/login", json=guest).json()["role"] == "viewer"
        assert viewer.put(SIM + "Users", json={"fault": True}).status_code == 403
        assert viewer.get("/api/members").status_code == 403
        assert admin.put(SIM + "Users", json={"fault": "yes"}).status_code == 422
        assert admin.put(SIM + "Unknown", json={"fault": True}).status_code == 404

        faulty = admin.put(SIM + "Users", json={"fault": True}).json()
        assert viewer.get("/api/overview").json() == faulty
        assert faulty["incidents"][0]["resolved"] is None

        workspace = admin.get("/api/auth/me").json()["tenant"]
        entry = {
            "id": uuid4().hex,
            "workspace": workspace,
            "service": "Users",
            "level": "error",
            "message": "foundation check",
            "time": "2026-12-23T12:00:00Z",
        }
        sent = httpx.post(
            second.url + "/ingest/logs",
            json={"entries": [entry]},
            headers={**HEADERS, "Authorization": "Bearer " + TOKEN},
            timeout=20,
        )
        assert sent.json() == {"stored": 1}

        assert other.post("/api/auth/signup", json=dict(OWNER, username="other")).status_code == 201
        assert not other.get("/api/overview").json()["incidents"]
        assert not other.get("/api/logs").json()["logs"]

        first.kill()
        assert viewer.get("/api/overview").json() == faulty
        first.launch()
        first.wait()

        # The admin cookie, the open incident and the log were not held by the killed process.
        assert admin.get("/api/overview").json() == faulty
        messages = [log["message"] for log in admin.get("/api/logs").json()["logs"]]
        assert messages == ["foundation check"]
        restored = admin.put(SIM + "Users", json={"fault": False}).json()
        assert restored["incidents"][0]["resolved"] is not None
        assert len(restored["incidents"]) == 1


def test_processes_do_not_interleave_changes(workers):
    first, second = workers
    with first.client() as a, second.client() as b, ThreadPoolExecutor(1) as pool:
        assert a.post("/api/auth/signup", json=OWNER).status_code == 201
        assert b.post("/api/auth/login", json=OWNER).status_code == 200
        # A slow faulty probe in one process must not reopen what the other has restored.
        for _ in range(3):
            fault = pool.submit(a.put, SIM + "Users", json={"fault": True})
            time.sleep(0.5)
            restored = b.put(SIM + "Users", json={"fault": False}).json()
            assert fault.result().status_code == 200
            assert restored["incidents"][0]["resolved"] is not None
            assert a.get("/api/overview").json() == restored
