"""Logs from HTTP ingestion through Kafka to storage."""

import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from test_ingestion import TOKEN, entry, messages
from test_ingestion import send as post

from apps.api.main import Settings, create_app
from services.log_stream import LogWorker, invalid_topic, parse

KAFKA = os.getenv("SENTINEL_TEST_KAFKA")
needs_kafka = pytest.mark.skipif(not KAFKA, reason="SENTINEL_TEST_KAFKA is not set")


def send(api, *entries):
    """Send a batch that must be accepted, so a busy broker is not mistaken for lost logs."""
    response = post(api, *entries)
    assert response.status_code == 202, response.text
    return response


def build(settings, servers, topic):
    changes = {"ingest_token": TOKEN, "kafka_servers": servers, "kafka_topic": topic}
    return create_app(Settings.model_validate(settings.model_dump() | changes))


@pytest.fixture
def topic():
    name = "test." + uuid4().hex
    yield name
    if KAFKA:
        admin = AdminClient({"bootstrap.servers": KAFKA})
        for deleted in admin.delete_topics(
            [name, invalid_topic(name)], request_timeout=30
        ).values():
            deleted.exception(30)


@pytest.fixture
def api(settings, topic):
    app = build(settings, KAFKA, topic)
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


@pytest.fixture
def worker(api, topic):
    running = LogWorker(KAFKA, api.app.state.logs, topic)
    yield running
    running.close()


def drain(worker, count):
    """Run the worker until it has finished `count` messages."""
    done, deadline = 0, time.monotonic() + 60
    while done < count:
        assert time.monotonic() < deadline, f"finished {done} of {count}"
        done += worker.step(0.5)
    assert done == count


def committed(worker, topic):
    parts = [TopicPartition(topic, number) for number in range(3)]
    return sum(max(0, p.offset) for p in worker.consumer.committed(parts, timeout=5))


def test_unreachable_kafka_gives_503(settings, monkeypatch):
    app = build(settings, "127.0.0.1:1", "test.closed")
    with TestClient(app, headers=HEADERS) as client:
        client.post("/api/auth/signup", json=OWNER)
        workspace = client.get("/api/auth/me").json()["tenant"]
        response = post(client, entry(workspace))
        assert response.status_code == 503
        assert response.json() == {"detail": "Log stream unavailable"}
        # Kafka is only needed for ingestion.
        assert client.get("/health/ready").status_code == 200
        assert not messages(client)
    app.state.store.engine.dispose()


@needs_kafka
def test_logs_are_stored_by_the_worker_in_order(api, worker):
    other = TestClient(api.app, headers=HEADERS)
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    theirs = other.get("/api/auth/me").json()["tenant"]
    batch = [entry(api.workspace, message=str(number)) for number in range(5)]
    response = send(api, *batch, entry(theirs, message="other"), entry("unknown"))
    assert response.status_code == 202
    assert response.json() == {"queued": 7}
    assert not messages(api)
    drain(worker, 7)
    assert messages(api) == ["4", "3", "2", "1", "0"]
    assert messages(other) == ["other"]
    # The sender may repeat a batch after a lost answer.
    send(api, *batch)
    drain(worker, 5)
    assert len(messages(api)) == 5


@needs_kafka
def test_http_validation_happens_before_kafka(api, worker):
    assert post(api, entry(api.workspace, level="loud")).status_code == 422
    assert post(api, entry(api.workspace), headers={}).status_code == 401
    send(api, entry(api.workspace, message="good"))
    drain(worker, 1)
    assert messages(api) == ["good"]


@needs_kafka
def test_invalid_messages_are_set_aside(api, worker, topic, caplog):
    send(api, entry(api.workspace, message="before"))
    producer = Producer({"bootstrap.servers": KAFKA})
    for value in (b"private not json", b'{"level":"private-level"}', b"\xff\xfe", None):
        producer.produce(topic, value, key=api.workspace)
    producer.flush(10)
    send(api, entry(api.workspace, message="after"))
    drain(worker, 6)
    assert messages(api) == ["after", "before"]
    assert "private" not in caplog.text

    reader = Consumer({"bootstrap.servers": KAFKA, "group.id": topic + "-check"})
    reader.assign([TopicPartition(invalid_topic(topic), 0, 0)])
    found = []
    deadline = time.monotonic() + 60
    while len(found) < 4 and time.monotonic() < deadline:
        found += [m for m in reader.consume(10, 0.5) if not m.error()]
    reader.close()
    assert [m.value() for m in found][0] == b"private not json"
    reasons = [dict(m.headers())["reason"].decode() for m in found]
    assert len(reasons) == 4
    assert reasons[0].startswith("json_invalid")
    assert not any("private" in reason for reason in reasons)


@needs_kafka
def test_storage_outage_loses_nothing(api, worker, topic, monkeypatch):
    send(api, *[entry(api.workspace, message=str(number)) for number in range(3)])
    store = worker.store.add

    def down(rows):
        raise OperationalError("private statement", {}, Exception("down"))

    monkeypatch.setattr(worker.store, "add", down)
    deadline = time.monotonic() + 60
    while not worker.failing:
        assert time.monotonic() < deadline
        assert worker.step(0.5) == 0
    assert committed(worker, topic) == 0
    monkeypatch.setattr(worker.store, "add", store)
    drain(worker, 3)
    assert messages(api) == ["2", "1", "0"]
    assert committed(worker, topic) == 3


@needs_kafka
def test_crash_after_storing_repeats_without_duplicates(api, worker, topic, monkeypatch):
    send(api, entry(api.workspace, message="once"))

    class Crash(BaseException):
        pass

    def die(self, batch):
        self.store.add([item.row() for item in parse(batch)[0]])
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(LogWorker, "handle", die)
        with pytest.raises(Crash):
            for _ in range(40):
                worker.step(0.5)
    assert messages(api) == ["once"]
    worker.consumer.close()
    worker.consumer = None
    drain(worker, 1)
    assert messages(api) == ["once"]


@needs_kafka
def test_replay_restores_lost_logs(api, worker, topic):
    start = datetime.now(UTC) - timedelta(minutes=1)
    send(api, *[entry(api.workspace, message=str(number)) for number in range(3)])
    drain(worker, 3)
    position = committed(worker, topic)
    with api.app.state.store.engine.begin() as db:
        db.execute(text("DELETE FROM logs"))
    assert worker.replay(datetime.now(UTC) + timedelta(hours=1)) == 0
    assert worker.replay(start) == 3
    assert worker.replay(start) == 0
    assert messages(api) == ["2", "1", "0"]
    assert committed(worker, topic) == position


@needs_kafka
def test_worker_process(api, topic, settings):
    """The real command, killed and started again while logs keep arriving."""
    url = settings.database_url
    env = os.environ | {
        "SENTINEL_KAFKA_SERVERS": KAFKA,
        "SENTINEL_KAFKA_TOPIC": topic,
        "SENTINEL_DB": str(settings.database),
        "SENTINEL_DATABASE_URL": url.get_secret_value() if url else "",
    }

    def start():
        return subprocess.Popen(  # noqa: S603 - fixed command
            [sys.executable, "-m", "services.log_worker"],
            cwd=Path(__file__).parents[2],
            env=env,
            stderr=subprocess.DEVNULL,
        )

    def deliver(message, **changes):
        """Repeat a refused entry like the real sender does. Its id prevents duplicates."""
        log = entry(api.workspace, message=message, **changes)
        deadline = time.monotonic() + 60
        while (response := post(api, log)).status_code == 503:
            assert time.monotonic() < deadline, response.text
        assert response.status_code == 202, response.text

    def wait_for(expected):
        deadline = time.monotonic() + 90
        while messages(api) != expected:
            assert time.monotonic() < deadline, messages(api)
            time.sleep(0.3)

    process = start()
    try:
        deliver("first")
        wait_for(["first"])
        process.kill()
        process.wait(10)
        # Waits in Kafka while no worker runs, and raises its alert afterwards.
        now = datetime.now(UTC).isoformat()
        deliver("second", level="error", time=now)
        process = start()
        wait_for(["second", "first"])
        (alert,) = api.get("/api/alerts").json()["alerts"]
        assert (alert["cause"], alert["count"], alert["resolved"]) == ("error", 1, None)
    finally:
        process.kill()
        process.wait(10)
