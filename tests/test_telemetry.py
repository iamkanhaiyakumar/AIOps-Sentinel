import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from apps.api.main import Settings, create_app
from conftest import HEADERS, OWNER
from demo.service import create_service
from services.telemetry import provider_from_env
from test_demo import Demo

SIM = "/api/simulation/Users"
VARIABLES = ("OTEL_EXPORTER_OTLP_ENDPOINT", "SENTINEL_TRACE_DIR")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


def recorder():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


@pytest.fixture
def traced(tmp_path):
    api_tracing, api_spans = recorder()
    demo_tracing, demo_spans = recorder()
    demo = Demo("Users", demo_tracing)
    urls = dict.fromkeys(("Payments", "Authentication"), "http://127.0.0.1:9") | {"Users": demo.url}
    app = create_app(Settings(database=tmp_path / "test.db", demo_urls=urls), api_tracing)
    with TestClient(app, headers=HEADERS) as client:
        client.post("/api/auth/signup", json=OWNER)
        api_spans.clear()
        yield client, api_spans, demo_spans
    demo.stop()
    app.state.store.engine.dispose()


def test_trace_crosses_processes(traced):
    client, api_spans, demo_spans = traced
    assert client.put(SIM, json={"fault": True}).status_code == 200
    spans = {s.context.span_id: s for s in api_spans.get_finished_spans()}
    change = next(s for s in spans.values() if s.name == "simulation.change")
    assert change.attributes["sentinel.service"] == "Users"
    assert change.attributes["sentinel.fault"] is True
    assert change.attributes["sentinel.latency_ms"] >= 1800
    assert spans[change.parent.span_id].name == "PUT /api/simulation/{service}"
    received = [s for s in demo_spans.get_finished_spans() if s.name in ("PUT /fault", "GET /work")]
    assert len(received) == 2
    for span in received:
        assert span.context.trace_id == change.context.trace_id
        assert spans[span.parent.span_id].parent.span_id == change.context.span_id


def test_failure_is_marked_as_error(traced):
    client, api_spans, _ = traced
    assert client.put("/api/simulation/Payments", json={"fault": True}).status_code == 502
    change = next(s for s in api_spans.get_finished_spans() if s.name == "simulation.change")
    assert change.status.status_code == StatusCode.ERROR
    assert "sentinel.latency_ms" not in change.attributes


def test_no_identity_or_secrets_in_spans(traced):
    client, api_spans, demo_spans = traced
    user = client.get("/api/auth/me").json()
    client.post("/api/auth/login", json=OWNER)
    client.put(SIM, json={"fault": False})
    dump = "".join(s.to_json() for s in (*api_spans.get_finished_spans(),
                                         *demo_spans.get_finished_spans()))
    assert "/api/auth/login" in dump
    for private in (OWNER["password"], client.cookies["sentinel"], user["tenant"], user["id"]):
        assert private not in dump


def test_health_checks_are_not_traced():
    provider, spans = recorder()
    client = TestClient(create_service("Users", provider))
    client.get("/health/live")
    assert not spans.get_finished_spans()


def test_disabled_without_destination():
    assert provider_from_env("test") is None


def test_file_export(tmp_path, monkeypatch):
    monkeypatch.setenv("SENTINEL_TRACE_DIR", str(tmp_path / "traces"))
    provider = provider_from_env("test")
    for name in ("one", "two"):
        with provider.get_tracer("t").start_as_current_span(name):
            pass
    lines = (tmp_path / "traces" / "test.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["name"] for line in lines] == ["one", "two"]
    assert json.loads(lines[0])["resource"]["attributes"]["service.name"] == "test"


def test_otlp_export(monkeypatch):
    received = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
        provider = provider_from_env("test")
        with provider.get_tracer("t").start_as_current_span("exported"):
            pass
        provider.shutdown()
    finally:
        server.shutdown()
        server.server_close()
    path, body = received[0]
    assert path == "/v1/traces"
    sent = ExportTraceServiceRequest.FromString(body)
    assert sent.resource_spans[0].scope_spans[0].spans[0].name == "exported"
