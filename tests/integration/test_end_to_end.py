"""One fault followed through every signal, with each service in its own process."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from conftest import HEADERS, OWNER

from services.faults import FAILING_FAULTS, FAULTS

COLLECTOR = os.getenv("SENTINEL_TEST_OTLP_URL")
KAFKA = os.getenv("SENTINEL_TEST_KAFKA")
PROMETHEUS = os.getenv("SENTINEL_PROMETHEUS_URL")
ROOT = Path(__file__).parents[2]
SIM = "/api/simulation/Users"
TOKEN = "testing-only-ingest-token-0123456789"  # noqa: S105 - test value
ERROR = 2  # The OpenTelemetry status code of a failed span.
pytestmark = pytest.mark.skipif(
    not (COLLECTOR and KAFKA and PROMETHEUS), reason="Needs the Collector, Kafka and Prometheus"
)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def eventually(check, what, seconds=60):
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, f"{what} did not arrive in time"
        time.sleep(0.5)
    return found


def flat(attributes):
    return {a["key"]: next(iter(a["value"].values()), None) for a in attributes}


class Stack:
    """Two API processes, one demo service and the log worker, as the scripts start them."""

    def __init__(self, settings, logs: Path):
        self.run = uuid4().hex
        self.logs = logs
        self.processes: dict[str, subprocess.Popen] = {}
        self.ports = {name: free_port() for name in ("api", "api2", "demo")}
        demo = f"http://127.0.0.1:{self.ports['demo']}"
        dead = "http://127.0.0.1:9"
        url = settings.database_url
        self.env = os.environ | {
            "SENTINEL_DATABASE_URL": url.get_secret_value() if url else "",
            "SENTINEL_DB": str(settings.database),
            "SENTINEL_REDIS_URL": os.getenv("SENTINEL_TEST_REDIS_URL", ""),
            "SENTINEL_KAFKA_SERVERS": KAFKA,
            "SENTINEL_KAFKA_TOPIC": "test-" + self.run,
            "SENTINEL_DEMO_URLS": f"Payments={dead},Authentication={dead},Users={demo}",
            "SENTINEL_INGEST_URL": f"http://127.0.0.1:{self.ports['api']}",
            "SENTINEL_INGEST_TOKEN": TOKEN,
            "OTEL_EXPORTER_OTLP_ENDPOINT": COLLECTOR,
            # Marks this run, because the Collector's files also hold earlier ones.
            "OTEL_RESOURCE_ATTRIBUTES": "test.run=" + self.run,
            "OTEL_BSP_SCHEDULE_DELAY": "500",
            "OTEL_BLRP_SCHEDULE_DELAY": "500",
        }

    def start(self):
        self.launch("worker", "services.log_worker")
        factories = {"api": "apps.api.main:factory", "api2": "apps.api.main:factory"}
        for name, app in (factories | {"demo": "demo.service:users"}).items():
            port = str(self.ports[name])
            self.launch(name, "uvicorn", app, "--factory", "--host", "127.0.0.1", "--port", port)
        for name, port in self.ports.items():
            eventually(lambda n=name, p=port: self.alive(n, p), name, 120)

    def launch(self, name, *module):
        with (self.logs / f"{name}.log").open("wb") as output:
            self.processes[name] = subprocess.Popen(  # noqa: S603 - fixed command
                [sys.executable, "-m", *module],
                cwd=ROOT,
                env=self.env,
                stdout=output,
                stderr=output,
            )

    def alive(self, name, port):
        log = self.logs / f"{name}.log"
        assert self.processes[name].poll() is None, log.read_text(encoding="utf-8")
        try:
            url = f"http://127.0.0.1:{port}/health/live"
            return httpx.get(url, timeout=5, trust_env=False).status_code == 200
        except httpx.TransportError:
            return False

    def client(self, name) -> httpx.Client:
        url = f"http://127.0.0.1:{self.ports[name]}"
        return httpx.Client(base_url=url, headers=HEADERS, timeout=30, trust_env=False)

    def stop(self, *names):
        for name in names or list(self.processes):
            process = self.processes.pop(name)
            process.kill()
            process.wait(10)

    def telemetry(self, signal: str) -> list[dict]:
        """What the Collector received from this run, one record or span at a time."""
        kinds = {"traces": ("resourceSpans", "scopeSpans", "spans")}
        outer, scope, inner = kinds.get(signal, ("resourceLogs", "scopeLogs", "logRecords"))
        found = []
        for line in (ROOT / f".local-telemetry/{signal}.jsonl").read_text("utf-8").splitlines():
            if self.run not in line or not line.endswith("}"):
                continue
            for resource in json.loads(line)[outer]:
                about = flat(resource["resource"]["attributes"])
                for group in resource[scope]:
                    for item in group[inner]:
                        details = flat(item.get("attributes", []))
                        found.append(item | {"attributes": details, "resource": about})
        return found


@pytest.fixture
def stack(settings, tmp_path):
    if not settings.database_url:
        pytest.skip("The containers run with PostgreSQL")
    stack = Stack(settings, tmp_path)
    try:
        stack.start()
        yield stack
    finally:
        stack.stop()
        from confluent_kafka.admin import AdminClient

        topic = "test-" + stack.run
        names = [topic, topic + ".invalid"]
        for deleted in AdminClient({"bootstrap.servers": KAFKA}).delete_topics(names).values():
            deleted.exception(30)


def changes(stack, count, answered):
    """The trace of each simulation change, oldest first, once all have arrived in full.

    Both processes send their spans on their own, so each part can arrive first.
    """

    def complete():
        spans = stack.telemetry("traces")
        steps = [s for s in spans if s["name"] == "simulation.change"]
        steps.sort(key=lambda s: int(s["startTimeUnixNano"]))
        traces = [[s for s in spans if s["traceId"] == step["traceId"]] for step in steps]
        # The root span ends last.
        rooted = [t for t in traces if any(not s.get("parentSpanId") for s in t)]
        worked = [t for t in traces if any(s["name"] == "GET /work" and s["kind"] == 2 for s in t)]
        complete = len(steps) == len(rooted) == count and len(worked) == answered
        return traces if complete else None

    return eventually(complete, "Traces")


def named(trace, name, service=None):
    (span,) = [
        s
        for s in trace
        if s["name"] == name and s["kind"] == 2 and service in (None, s["resource"]["service.name"])
    ]
    return span


def query(expression):
    response = httpx.get(
        f"{PROMETHEUS}/api/v1/query", params={"query": expression}, trust_env=False
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["result"]


def test_faults_can_be_followed_through_every_signal(stack):
    kinds = [kind for fault in FAULTS for kind in (fault, False)]
    with stack.client("api") as owner, stack.client("api2") as second:
        assert owner.post("/api/auth/signup", json=OWNER).status_code == 201
        tenant = owner.get("/api/auth/me").json()["tenant"]
        assert second.post("/api/auth/login", json=OWNER).status_code == 200
        for kind in kinds:
            assert owner.put(SIM, json={"fault": kind}).status_code == 200
        assert second.put(SIM, json={"fault": False}).status_code == 200
        kinds.append(False)

        # Traces: each change is one tree that crosses both processes.
        traces = changes(stack, len(kinds), len(kinds))

        def all_logs():
            found = stack.telemetry("logs")
            work = [r for r in found if "cpu_ms" in r["attributes"]]
            return found if len(work) == len(kinds) else None

        logs = eventually(all_logs, "Logs")
        for kind, trace in zip(kinds, traces, strict=True):
            ids = {s["spanId"] for s in trace}
            assert len([s for s in trace if not s.get("parentSpanId")]) == 1
            assert all(s.get("parentSpanId") in ids for s in trace if s.get("parentSpanId"))
            assert {s["resource"]["service.name"] for s in trace} == {"sentinel-api", "demo-users"}
            change = next(s for s in trace if s["name"] == "simulation.change")
            assert change["attributes"]["sentinel.fault"] is bool(kind)
            work = named(trace, "GET /work", "demo-users")
            assert (work.get("status", {}).get("code") == ERROR) == (kind in FAILING_FAULTS)

            # Logs: both processes wrote to this trace, and the times agree.
            joined = [r for r in logs if r.get("traceId") == trace[0]["traceId"]]
            assert {r["resource"]["service.name"] for r in joined} == {"sentinel-api", "demo-users"}
            (done,) = [r for r in joined if "cpu_ms" in r["attributes"]]
            took = (int(work["endTimeUnixNano"]) - int(work["startTimeUnixNano"])) / 1e6
            assert 0 <= took - int(done["attributes"]["duration_ms"]) < 2000

            # The same log reached the workspace's own log list through Kafka and the worker.
            shown = eventually(
                lambda t=trace: owner.get("/api/logs", params={"trace_id": t[0]["traceId"]}).json()[
                    "logs"
                ],
                "Workspace logs",
            )
            assert [log["message"] for log in shown] == [done["body"]["stringValue"]]

        # Live alerts: one for each fault, with its cause, raised by the worker and closed again.
        alerts = owner.get("/api/alerts").json()["alerts"][::-1]
        assert [alert["cause"] for alert in alerts] == list(FAULTS)
        assert all(alert["resolved"] for alert in alerts)
        waits = [alert["raised"] - alert["first_at"] for alert in alerts]
        print("milliseconds from log to alert:", waits)
        assert max(waits) < 10_000

        # Metrics: every request is counted once, and two API processes stay apart.
        count = "http_server_duration_milliseconds_count"
        instances = {
            name: {
                r["resource"]["service.instance.id"]
                for r in logs
                if r["resource"]["service.name"] == name
            }
            for name in ("sentinel-api", "demo-users", "log-worker")
        }
        assert [len(ids) for ids in instances.values()] == [2, 1, 1]

        def counted(job, target, by="http_status_code"):
            chosen = "|".join(instances[job])
            labels = f'job="{job}",instance=~"{chosen}",http_target="{target}"'
            rows = query(f"sum by ({by}) ({count}{{{labels}}})")
            return {row["metric"][by]: int(float(row["value"][1])) for row in rows}

        expected = {"200": len(kinds) - 2, "500": 1, "503": 1}
        eventually(lambda: counted("demo-users", "/work") == expected, "Work metrics")
        eventually(
            lambda: (
                sorted(counted("sentinel-api", "/api/simulation/{service}", "instance").values())
                == [1, len(kinds) - 1]
            ),
            "API metrics",
        )

        # An unreachable service is visible from the API's side alone.
        stack.stop("demo")
        assert owner.put(SIM, json={"fault": True}).status_code == 502
        failed = changes(stack, len(kinds) + 1, len(kinds))[-1]
        assert {s["resource"]["service.name"] for s in failed} == {"sentinel-api"}
        assert any(s.get("status", {}).get("code") == ERROR for s in failed)
        eventually(
            lambda: [
                r
                for r in stack.telemetry("logs")
                if r.get("traceId") == failed[0]["traceId"] and r["severityText"] == "error"
            ],
            "The error log",
        )

        # Nothing private was collected, and no value names an injected fault.
        records = stack.telemetry("traces") + stack.telemetry("logs")
        everything = json.dumps(records)
        for secret in (tenant, OWNER["password"], TOKEN, *owner.cookies.values()):
            assert secret not in everything
        for record in records:
            values = [record.get("name"), *record["attributes"].values()]
            assert not set(FAULTS) & {v for v in values if isinstance(v, str)}
