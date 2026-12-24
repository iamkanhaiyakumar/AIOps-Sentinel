import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import get_args
from uuid import uuid4

import httpx
import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_demo import Demo

from apps.api import main
from apps.api.main import create_app
from services.log_shipper import LogShipper
from services.log_store import LogStore
from services.monitor import SERVICES

TOKEN = "testing-only-ingestion-token-0123456789"
AUTH = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
def api(settings):
    app = create_app(main.Settings(**(settings.model_dump() | {"ingest_token": TOKEN})))
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


def entry(workspace, **changes):
    return {
        "id": uuid4().hex,
        "workspace": workspace,
        "service": "Users",
        "level": "info",
        "message": "work completed",
        "time": "2026-12-23T10:00:00.250+00:00",
        "attributes": {"duration_ms": 83},
    } | changes


def send(api, *entries, headers=AUTH):
    return api.post("/ingest/logs", json={"entries": list(entries)}, headers=headers)


def messages(client, **params):
    return [row["message"] for row in client.get("/api/logs", params=params).json()["logs"]]


def test_ingest_and_read(api):
    trace_id = "ab" * 16
    assert send(api, entry(api.workspace, trace_id=trace_id)).json() == {"stored": 1}
    row = api.get("/api/logs").json()["logs"][0]
    assert row.pop("seq") > 0
    assert row.pop("pattern") > 0
    assert row == {
        "service": "Users",
        "level": "info",
        "message": "work completed",
        "trace": trace_id,
        "attributes": {"duration_ms": 83},
        "at": 1798020000250,
    }


def test_token_is_required(api, tmp_path):
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer "}):
        assert send(api, entry(api.workspace), headers=headers).status_code == 401
    # Without a configured token, ingestion is closed.
    closed = create_app(main.Settings(database=tmp_path / "closed.db"))
    with TestClient(closed, headers=HEADERS) as client:
        empty = {"Authorization": "Bearer "}
        assert send(client, entry(api.workspace), headers=empty).status_code == 401
    closed.state.store.engine.dispose()
    assert not messages(api)


def test_repeats_and_unknown_workspaces_are_skipped(api):
    first = entry(api.workspace)
    assert send(api, first, entry("unknown")).json() == {"stored": 1}
    assert send(api, first, entry(api.workspace)).json() == {"stored": 1}
    assert len(messages(api)) == 2


def test_workspaces_are_isolated(api):
    other = TestClient(api.app, headers=HEADERS)
    assert other.get("/api/logs").status_code == 401
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    send(api, entry(api.workspace, message="private"))
    assert messages(api) == ["private"]
    assert not messages(other)
    assert not messages(other, contains="private")


def test_viewer_can_read(api):
    guest = dict(OWNER, username="guest")
    api.post("/api/members", json=guest | {"role": "viewer"})
    send(api, entry(api.workspace))
    viewer = TestClient(api.app, headers=HEADERS)
    viewer.post("/api/auth/login", json=guest)
    assert messages(viewer) == ["work completed"]


def test_search_and_paging(api):
    trace_id = "cd" * 16
    send(
        api,
        entry(api.workspace, message="100% done"),
        entry(api.workspace, message="1000 done", service="Payments"),
        entry(api.workspace, message="Timeout", level="warning", trace_id=trace_id),
    )
    assert messages(api) == ["Timeout", "1000 done", "100% done"]
    assert messages(api, service="Payments") == ["1000 done"]
    assert messages(api, level="warning") == ["Timeout"]
    assert messages(api, trace_id=trace_id) == ["Timeout"]
    assert messages(api, contains="TIME") == ["Timeout"]
    assert messages(api, contains="100%") == ["100% done"]
    assert not messages(api, contains="' OR 1=1 --")
    page = api.get("/api/logs", params={"limit": 2}).json()
    assert len(page["logs"]) == 2
    rest = api.get("/api/logs", params={"limit": 2, "before": page["next"]}).json()
    assert [row["message"] for row in rest["logs"]] == ["100% done"]
    assert rest["next"] is None


def test_invalid_input(api):
    for bad in (
        {"level": "loud"},
        {"service": "Other"},
        {"message": ""},
        {"message": "x" * 2001},
        {"time": "2026-12-23T10:00:00"},
        {"trace_id": "xyz"},
        {"attributes": {"nested": {}}},
        {"extra": 1},
    ):
        assert send(api, entry(api.workspace, **bad)).status_code == 422
    # The standard encoder writes a bare NaN, which strict JSON forbids.
    nan = json.dumps({"entries": [entry(api.workspace, attributes={"value": float("nan")})]})
    assert api.post("/ingest/logs", content=nan, headers=AUTH).status_code == 422
    assert send(api).status_code == 422
    assert send(api, *[entry(api.workspace)] * 101).status_code == 422
    for bad in ({"limit": 0}, {"limit": 101}, {"service": "x"}, {"before": 0}, {"contains": "\0"}):
        assert api.get("/api/logs", params=bad).status_code == 422
    assert send(api, entry(api.workspace, message="a\0b")).status_code == 202
    assert messages(api) == ["a\ufffdb"]


def test_body_size_is_limited(api):
    big = b"x" * (main.MAX_BODY + 1)
    assert api.post("/ingest/logs", content=big, headers=AUTH).status_code == 413
    assert api.post("/ingest/logs", content=iter([b"x"]), headers=AUTH).status_code == 411


def test_old_logs_are_removed_per_workspace(api):
    other = TestClient(api.app, headers=HEADERS)
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    send(api, entry(other.get("/api/auth/me").json()["tenant"], message="other"))
    engine = api.app.state.store.engine
    small = LogStore(engine, retained=3)
    for number in range(5):
        row = entry(api.workspace, message=str(number))
        small.add([row | {"tenant": row.pop("workspace"), "trace": None, "at": 1}])
    assert messages(api) == ["4", "3", "2"]
    assert messages(other) == ["other"]
    with engine.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM logs")) == 4


def test_service_names_match():
    assert set(get_args(main.Service)) == set(SERVICES)


@pytest.fixture
def shipper(api):
    """A shipper whose HTTP client talks to the test API instead of the network."""
    ship = LogShipper("http://testserver", TOKEN, "Users", capacity=3, interval=60)
    ship.http.close()
    ship.http = TestClient(api.app, headers=HEADERS | AUTH)
    log = logging.getLogger("test.shipper")
    log.setLevel(logging.INFO)
    log.addHandler(ship)
    yield ship, log
    log.removeHandler(ship)
    ship.close()


def test_shipper_retries_without_repeats(api, shipper, monkeypatch):
    ship, log = shipper
    log.info("no workspace")
    log.info("kept", extra={"workspace": api.workspace, "fields": {"duration_ms": 5}})
    app_token = ship.http.headers["Authorization"]
    ship.http.headers["Authorization"] = "Bearer wrong"
    ship.flush()
    assert ship.failing
    assert not messages(api)
    ship.http.headers["Authorization"] = app_token
    # Delivered, but the answer is lost: the same batch is sent again.
    sent = ship._send
    monkeypatch.setattr(ship, "_send", lambda: sent() and False)
    ship.flush()
    monkeypatch.setattr(ship, "_send", sent)
    ship.flush()
    assert messages(api) == ["kept"]
    assert not ship.failing


def test_full_buffer_drops_and_counts(api, shipper):
    ship, log = shipper
    for number in range(5):
        log.info(str(number), extra={"workspace": api.workspace})
    assert ship.dropped == 2
    ship.close()
    assert messages(api) == ["2", "1", "0"]


def test_demo_service_logs_symptoms_only(caplog):
    demo = Demo("Users")
    try:
        headers = {"X-Workspace": "test"}
        with caplog.at_level(logging.INFO, "sentinel"):
            httpx.get(demo.url + "/work", headers=headers)
            httpx.put(demo.url + "/fault", json={"fault": True}, headers=headers)
            httpx.get(demo.url + "/work", headers=headers)
            time.sleep(0.05)
    finally:
        demo.stop()
    rows = [r for r in caplog.records if getattr(r, "workspace", None)]
    assert [(r.levelname, r.getMessage()) for r in rows] == [
        ("INFO", "work completed"),
        ("WARNING", "work exceeded its time budget"),
    ]
    assert rows[1].fields["duration_ms"] >= 1800


def patterns(client, **params):
    return client.get("/api/log-patterns", params=params).json()["patterns"]


def test_logs_are_grouped_into_patterns(api):
    repeated = entry(api.workspace, message="payment 7 failed after 120ms", level="error")
    send(api, repeated, entry(api.workspace, message="payment 8 failed after 99ms", level="error"))
    send(api, repeated, entry(api.workspace, message="ready"))
    first, second = patterns(api)
    assert first["template"] == "payment <num> failed after <num>ms"
    # The repeated entry is not counted again.
    assert (first["count"], first["level"], second["count"]) == (2, "error", 1)
    assert len(patterns(api, limit=1)) == 1
    assert messages(api, pattern=first["id"]) == [
        "payment 8 failed after 99ms",
        "payment 7 failed after 120ms",
    ]
    for bad in ({"limit": 0}, {"limit": 101}):
        assert api.get("/api/log-patterns", params=bad).status_code == 422
    for bad in ("0", "x"):
        assert api.get("/api/logs", params={"pattern": bad}).status_code == 422


def test_patterns_are_isolated(api):
    other = TestClient(api.app, headers=HEADERS)
    assert other.get("/api/log-patterns").status_code == 401
    other.post("/api/auth/signup", json=dict(OWNER, username="other"))
    send(api, entry(api.workspace, message="private words"))
    (mine,) = patterns(api)
    assert not patterns(other)
    assert not messages(other, pattern=mine["id"])
    send(api, entry(other.get("/api/auth/me").json()["tenant"], message="private words"))
    (theirs,) = patterns(other)
    assert theirs["id"] != mine["id"]
    assert patterns(api) == [mine]


def test_old_patterns_make_room_for_new_ones(api):
    small = LogStore(api.app.state.store.engine, patterns=2)
    for number, word in enumerate(("alpha", "beta", "gamma")):
        row = entry(api.workspace, message=word)
        small.add([row | {"tenant": row.pop("workspace"), "trace": None, "at": number}])
    assert {row["template"] for row in patterns(api)} == {"beta", "gamma"}
    assert len(messages(api)) == 3


def test_parallel_writers_share_a_pattern(api):
    def write(number):
        return send(api, entry(api.workspace, message=f"job {number} done")).status_code

    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(write, range(24))) == {202}
    (only,) = patterns(api)
    assert only["count"] == 24


def test_databases_from_before_patterns_are_upgraded(api):
    engine = api.app.state.store.engine
    send(api, entry(api.workspace, message="old"))
    with engine.begin() as db:
        db.execute(text("ALTER TABLE logs DROP COLUMN pattern"))
        db.execute(text("DROP TABLE log_patterns"))
    LogStore(engine)
    send(api, entry(api.workspace, message="new"))
    assert messages(api) == ["new", "old"]
    assert [row["pattern"] is None for row in api.get("/api/logs").json()["logs"]] == [False, True]
    assert [row["template"] for row in patterns(api)] == ["new"]
