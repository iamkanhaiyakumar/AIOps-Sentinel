import json
import logging

import pytest
from conftest import HEADERS, OWNER
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from test_telemetry import recorder

from apps.api.main import Settings, create_app
from services.logs import JsonFormatter, logger


@pytest.fixture
def lines():
    """Collect log lines exactly as a process would write them."""
    output = []

    class Collect(logging.Handler):
        def emit(self, record):
            output.append(json.loads(self.format(record)))

    handler = Collect()
    handler.setFormatter(JsonFormatter("test"))
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield output
    logger.removeHandler(handler)
    logger.setLevel(level)


def test_requests_are_logged_without_private_data(client, lines):
    user = client.get("/api/auth/me").json()
    client.post("/api/auth/login", json=OWNER)
    client.patch("/api/members/secret-member-id", json={"role": "viewer"})
    client.get("/no/such/secret-path")
    assert lines[0]["message"] == "request"
    assert lines[0]["service"] == "test"
    assert (lines[0]["method"], lines[0]["route"], lines[0]["status"]) == (
        "GET",
        "/api/auth/me",
        200,
    )
    assert lines[2]["route"] == "/api/members/{uid}"
    assert (lines[3]["route"], lines[3]["status"]) == (None, 404)
    dump = json.dumps(lines)
    for private in (
        OWNER["password"],
        OWNER["username"],
        client.cookies["sentinel"],
        user["tenant"],
        user["id"],
        "secret-",
    ):
        assert private not in dump


def test_healthy_checks_are_quiet(client, lines):
    client.get("/health/live")
    assert not lines


def test_storage_failure_hides_connection_details(client, lines, monkeypatch):
    def broken(*args):
        raise OperationalError("SELECT 1", {}, Exception("password=hunter2"))

    monkeypatch.setattr(client.app.state.store, "snapshot", broken)
    assert client.get("/health/ready").status_code == 503
    assert [line["level"] for line in lines] == ["error", "error"]
    assert lines[0]["error"] == "OperationalError"
    assert lines[1]["status"] == 503
    assert "hunter2" not in json.dumps(lines)


def test_unexpected_error_is_logged_with_traceback(client, lines, monkeypatch):
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(client.app.state.store, "snapshot", broken)
    with pytest.raises(RuntimeError):
        client.get("/api/overview")
    assert lines[-1]["status"] == 500
    assert "RuntimeError: boom" in lines[-1]["exception"]


def test_log_lines_carry_the_trace_id(tmp_path, lines):
    provider, spans = recorder()
    app = create_app(Settings(database=tmp_path / "test.db"), provider)
    with TestClient(app, headers=HEADERS) as client:
        client.get("/api/auth/me")
    app.state.store.engine.dispose()
    trace_ids = {f"{span.context.trace_id:032x}" for span in spans.get_finished_spans()}
    assert {lines[0]["trace_id"]} == trace_ids
