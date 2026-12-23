import json
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider

from demo.service import create_service
from services.logs import logger
from services.telemetry import (
    OtlpLogHandler,
    export_logs_from_env,
    meter_provider,
    metrics_from_env,
    provider_from_env,
)

COLLECTOR = os.getenv("SENTINEL_TEST_OTLP_URL")
METRICS = os.getenv("SENTINEL_COLLECTOR_METRICS_URL")
FILES = Path(__file__).parents[2] / ".local-telemetry"
needs_collector = pytest.mark.skipif(not COLLECTOR, reason="SENTINEL_TEST_OTLP_URL is not set")
WORK = {"X-Workspace": "private-workspace"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("SENTINEL_TRACE_DIR", raising=False)
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]
    root.setLevel(logging.INFO)
    yield
    root.setLevel(level)
    root.handlers[:] = handlers


def eventually(check, seconds=15):
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, "the Collector did not deliver in time"
        time.sleep(0.3)
    return found


def test_logs_keep_the_trace_and_drop_the_workspace():
    exporter = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    handler = OtlpLogHandler(provider, "test")
    logging.getLogger().addHandler(handler)
    with TracerProvider().get_tracer("t").start_as_current_span("work") as span:
        logger.warning("slow", extra={"workspace": "private", "fields": {"duration_ms": 1820}})
    # Exporter failures must not be exported again.
    logging.getLogger("opentelemetry.exporter").error("collector down")
    (sent,) = exporter.get_finished_logs()
    record = sent.log_record
    assert record.body == "slow"
    assert record.severity_text == "warning"
    assert record.trace_id == span.get_span_context().trace_id
    assert dict(record.attributes) == {"logger": "sentinel", "duration_ms": 1820}


def test_metrics_use_routes_and_ignore_the_host_header():
    reader = InMemoryMetricReader()
    client = TestClient(create_service("Users", metrics=meter_provider("test", reader)))
    client.get("/work", headers={**WORK, "Host": "attacker.example"})
    client.get("/private-path")
    client.get("/health/live")
    dump = reader.get_metrics_data().to_json()
    assert '"/work"' in dump
    for unwanted in ("attacker.example", "private", "/health"):
        assert unwanted not in dump


def test_nothing_is_sent_without_an_endpoint():
    assert metrics_from_env("test") is None
    assert export_logs_from_env("test") is None


@needs_collector
def test_collector_receives_all_three_signals(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", COLLECTOR)
    name = "test-" + uuid4().hex[:12]
    providers = [export_logs_from_env(name), provider_from_env(name), metrics_from_env(name)]
    client = TestClient(create_service("Users", providers[1], providers[2]))
    assert client.get("/work", headers=WORK).status_code == 200
    for provider in providers:
        provider.shutdown()

    def lines(file):
        path = FILES / file
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return [line for line in text.splitlines() if name in line]

    traces = eventually(lambda: lines("traces.jsonl"))
    logs = eventually(lambda: lines("logs.jsonl"))
    metrics = eventually(
        lambda: [
            line
            for line in httpx.get(METRICS, timeout=5, trust_env=False).text.splitlines()
            if name in line and "http_server_duration" in line
        ]
    )
    assert any('http_target="/work"' in line for line in metrics)
    received = "\n".join(traces + logs + metrics)
    assert "work completed" in received
    assert WORK["X-Workspace"] not in received
    # A log can be joined to its trace.
    record = json.loads(logs[0])["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
    assert record["traceId"]
    assert record["traceId"] in "\n".join(traces)


@needs_collector
def test_collector_rejects_invalid_data():
    for path in ("traces", "metrics", "logs"):
        response = httpx.post(
            f"{COLLECTOR}/v1/{path}",
            content=b"not json",
            headers={"Content-Type": "application/json"},
            trust_env=False,
        )
        assert response.status_code == 400
