import time
from datetime import UTC, datetime

import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from test_ingestion import TOKEN, entry, send

from apps.api import main
from services.log_store import LogStore
from services.metrics import BUCKETS, Metrics, percentile, period

MINUTE = 60_000


@pytest.fixture
def api(settings):
    app = main.create_app(main.Settings(**(settings.model_dump() | {"ingest_token": TOKEN})))
    with TestClient(app, headers=HEADERS) as client:
        assert client.post("/api/auth/signup", json=OWNER).status_code == 201
        client.workspace = client.get("/api/auth/me").json()["tenant"]
        yield client
    app.state.store.engine.dispose()


def ago(minutes):
    return datetime.fromtimestamp(time.time() - minutes * 60, UTC).isoformat()


def work(workspace, minutes, duration, service="Users", level="info", trace=None, **usage):
    message = {"error": "connection to dependency failed"}.get(level, "work completed")
    values = {"duration_ms": duration, "cpu_ms": 0, "database_ms": 30, "memory_mb": 0} | usage
    changes = {"service": service, "level": level, "message": message, "attributes": values}
    return entry(workspace, time=ago(minutes), trace_id=trace, **changes)


def named(items, name):
    return next(item for item in items if item["name"] == name)


def test_percentile():
    assert percentile([], 0.95) is None
    assert percentile([7], 0.95) == 7
    assert percentile(list(range(1, 101)), 0.95) == 95
    assert percentile([1, 2, 3, 4], 0.5) == 2


def test_periods_begin_at_round_times():
    start, step = period(60, 1_000_000_000_123)
    assert step == 2 * MINUTE
    assert start % step == 0
    # The last step contains the present, also when it has just begun.
    for now in (1_000_000_000_123, start + 5 * step):
        begin, _ = period(60, now)
        assert begin + (BUCKETS - 1) * step <= now < begin + BUCKETS * step


def test_metrics_of_each_service(api):
    w = api.workspace
    send(
        api,
        work(w, 1, 80),
        work(w, 1, 90),
        work(w, 1, 1900, level="warning"),
        work(w, 1, 20, level="error"),
        work(w, 90, 80),
        work(w, 1, 60, service="Payments"),
        entry(w, time=ago(1), message="started", attributes={}),
        entry(w, time=ago(1), attributes={"duration_ms": "80"}),
        entry(w, time=ago(1), attributes={"duration_ms": True}),
    )
    found = api.get("/api/metrics").json()
    assert found["threshold"] == 500
    assert found["complete"]
    users = named(found["services"], "Users")
    assert {k: v for k, v in users.items() if k not in ("name", "points")} == {
        "state": "problem",
        "count": 4,
        "failed": 1,
        "slow": 1,
        "p50": 80,
        "p95": 1900,
    }
    assert len(users["points"]) == BUCKETS
    assert sum(point["count"] for point in users["points"]) == 4
    assert [p["at"] for p in users["points"]][:2] == [
        found["start"],
        found["start"] + found["step"],
    ]
    assert named(found["services"], "Payments")["count"] == 1
    assert named(found["services"], "Authentication")["p95"] is None
    longer = api.get("/api/metrics", params={"minutes": 360}).json()
    assert named(longer["services"], "Users")["count"] == 5


def test_removed_logs_are_admitted(api):
    store = api.app.state.store
    logs = LogStore(store.engine, retained=3)
    numbers = Metrics(logs, main.Analyst(500))
    assert numbers.series(api.workspace, 60)["complete"]
    rows = [work(api.workspace, 3, 80) for _ in range(5)]
    logs.add([main.LogEntry(**row).row() for row in rows])
    assert not numbers.series(api.workspace, 60)["complete"]


def test_histogram_uses_the_filters(api):
    w = api.workspace
    send(
        api,
        work(w, 1, 80, trace="ab" * 16),
        work(w, 1, 20, level="error"),
        work(w, 1, 60, service="Payments"),
        work(w, 200, 80),
    )

    def total(**params):
        points = api.get("/api/logs/histogram", params=params).json()["points"]
        assert len(points) == BUCKETS
        counts = {}
        for point in points:
            for level, count in point["levels"].items():
                counts[level] = counts.get(level, 0) + count
        return counts

    assert total() == {"info": 2, "error": 1}
    assert total(service="Users") == {"info": 1, "error": 1}
    assert total(contains="CONNECTION") == {"error": 1}
    assert total(contains="100%") == {}
    assert total(trace_id="ab" * 16) == {"info": 1}
    assert total(minutes=360) == {"info": 3, "error": 1}


def test_search_in_a_period(api):
    send(api, work(api.workspace, 5, 80), work(api.workspace, 60, 90))
    now = round(time.time() * 1000)
    found = api.get("/api/logs", params={"since": now - 10 * MINUTE}).json()["logs"]
    assert [log["attributes"]["duration_ms"] for log in found] == [80]
    found = api.get("/api/logs", params={"until": now - 10 * MINUTE}).json()["logs"]
    assert [log["attributes"]["duration_ms"] for log in found] == [90]


def test_service_map_shows_what_logs_prove(api):
    w = api.workspace
    slow = {"level": "warning", "database_ms": 1900}
    send(
        api,
        work(w, 9, 80, trace="ab" * 16),
        work(w, 8, 1950, **slow),
        work(w, 7, 60, service="Payments", trace="ab" * 16),
        work(w, 6, 20, service="Payments", level="error", database_ms=0),
        work(w, 5, 60, service="Payments", trace="cd" * 16, database_ms=0),
    )
    found = api.get("/api/service-map").json()
    states = {s["name"]: s["state"] for s in found["services"]}
    assert states == {"Payments": "healthy", "Authentication": "unknown", "Users": "problem"}
    edges = {(e["source"], e["target"]): (e["count"], e["state"]) for e in found["edges"]}
    assert edges == {
        ("Users", "Database"): (2, "problem"),
        ("Payments", "Database"): (1, "healthy"),
        # It failed once, but the latest work succeeded.
        ("Payments", "Unknown dependency"): (1, "healthy"),
    }
    assert found["shared"] == [{"services": ["Payments", "Users"], "count": 1}]


@pytest.mark.parametrize(
    "path",
    [
        "metrics?minutes=0",
        "metrics?minutes=1441",
        "metrics?minutes=abc",
        "service-map?minutes=99999",
        "logs/histogram?service=Other",
        "logs/histogram?contains=%00",
        "logs?since=-1",
        "logs?until=9999999999999999999",
    ],
)
def test_invalid_input(api, path):
    assert api.get("/api/" + path).status_code == 422


def test_other_workspaces_and_strangers_see_nothing(api):
    send(api, work(api.workspace, 1, 80), work(api.workspace, 1, 20, level="error"))
    paths = ("metrics", "service-map", "logs/histogram")
    with TestClient(api.app, headers=HEADERS) as other:
        for path in paths:
            assert other.get("/api/" + path).status_code == 401
        assert other.post("/api/checks/Users").status_code == 401
        body = {"username": "stranger", "password": "testing-only-password"}
        assert other.post("/api/auth/signup", json=body).status_code == 201
        assert all(not s["count"] for s in other.get("/api/metrics").json()["services"])
        assert other.get("/api/service-map").json()["edges"] == []
        points = other.get("/api/logs/histogram").json()["points"]
        assert all(point["levels"] == {} for point in points)


def test_check_measures_the_current_state(api):
    assert api.post("/api/checks/Users").json() == {
        "service": "Users",
        "latency": 83,
        "failed": False,
    }
    api.put("/api/simulation/Users", json={"fault": "latency"})
    assert api.post("/api/checks/Users").json()["latency"] > 500
    # A check neither ends the fault nor opens a second incident.
    overview = api.get("/api/overview").json()
    assert [i["resolved"] for i in overview["incidents"]] == [None]
    assert api.post("/api/checks/Other").status_code == 404


def test_viewers_cannot_check(api):
    body = {"username": "watcher", "password": "testing-only-password", "role": "viewer"}
    assert api.post("/api/members", json=body).status_code == 201
    with TestClient(api.app, headers=HEADERS) as viewer:
        login = {k: body[k] for k in ("username", "password")}
        assert viewer.post("/api/auth/login", json=login).status_code == 200
        assert viewer.get("/api/metrics").status_code == 200
        assert viewer.post("/api/checks/Users").status_code == 403
