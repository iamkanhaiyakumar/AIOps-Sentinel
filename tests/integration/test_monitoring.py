"""Metrics from a demo service through the Collector and Prometheus to Grafana."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from demo.service import create_service
from services.telemetry import metrics_from_env

PROMETHEUS = os.getenv("SENTINEL_PROMETHEUS_URL")
GRAFANA = os.getenv("SENTINEL_GRAFANA_URL")
COLLECTOR = os.getenv("SENTINEL_TEST_OTLP_URL")
ROOT = Path(__file__).parents[2]
DASHBOARD = json.loads(
    (ROOT / "infrastructure/grafana/dashboards/services.json").read_text(encoding="utf-8")
)
pytestmark = pytest.mark.skipif(
    not (PROMETHEUS and GRAFANA and COLLECTOR), reason="Monitoring is not running"
)


def query(expression):
    response = httpx.get(
        f"{PROMETHEUS}/api/v1/query", params={"query": expression}, trust_env=False
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["result"]


def test_alert_rules():
    docker = shutil.which("docker")
    result = subprocess.run(  # noqa: S603 - fixed command
        [docker, "compose", "exec", "-T", "prometheus", "promtool", "test", "rules"]
        + ["/etc/prometheus/alerts.test.yml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_request_metrics_reach_prometheus(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", COLLECTOR)
    name = "test-" + uuid4().hex[:12]
    metrics = metrics_from_env(name)
    client = TestClient(create_service("Users", metrics=metrics))
    for _ in range(3):
        assert client.get("/work", headers={"X-Workspace": "private-workspace"}).status_code == 200
    metrics.shutdown()
    selector = f'http_server_duration_milliseconds_count{{job="{name}"}}'
    deadline = time.monotonic() + 40
    while not (found := query(selector)):
        assert time.monotonic() < deadline, "Prometheus did not store the metric in time"
        time.sleep(1)
    assert found[0]["value"][1] == "3"
    assert found[0]["metric"]["http_target"] == "/work"
    assert "private-workspace" not in json.dumps(found)


def test_grafana_serves_the_dashboard_read_only():
    with httpx.Client(base_url=GRAFANA, trust_env=False, timeout=20) as grafana:
        saved = grafana.get("/api/dashboards/uid/sentinel-services").json()
        assert saved["meta"]["provisioned"] is True
        assert saved["meta"]["canSave"] is False
        assert len(saved["dashboard"]["panels"]) == len(DASHBOARD["panels"])
        for login in (None, ("admin", "admin")):
            change = grafana.post("/api/dashboards/db", json={"dashboard": DASHBOARD}, auth=login)
            assert change.status_code in (401, 403)
            assert grafana.get("/api/admin/settings", auth=login).status_code in (401, 403)


@pytest.mark.parametrize("panel", DASHBOARD["panels"], ids=lambda panel: panel["title"])
def test_panel_queries_run_through_grafana(panel):
    queries = [
        {**target, "datasource": panel["datasource"], "intervalMs": 10000, "maxDataPoints": 100}
        for target in panel["targets"]
    ]
    response = httpx.post(
        f"{GRAFANA}/api/ds/query",
        json={"queries": queries, "from": "now-30m", "to": "now"},
        trust_env=False,
        timeout=20,
    )
    assert response.status_code == 200, response.text
    assert all("error" not in result for result in response.json()["results"].values())
