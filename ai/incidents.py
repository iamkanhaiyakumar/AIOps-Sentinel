"""Collect labelled incidents by injecting faults into the real demo services.

Run from the project folder: python -m ai.incidents
Each incident is one healthy and one faulty request in its own workspace. The file keeps what the
services logged, exactly as the application would store it, and the injected cause as the answer.
"""

import json
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from ai.features import PROCESSED
from demo.service import PROFILES, create_service
from services.faults import FAULTS

PER_CAUSE = 20
# These use a real resource, so one at a time: together they would disturb each other.
HEAVY = ("cpu", "memory")
FILE = PROCESSED / "incidents.jsonl"


class Collector(logging.Handler):
    """Keep each workspace's log entries in memory."""

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[str, list[dict]] = defaultdict(list)

    def emit(self, record: logging.LogRecord) -> None:
        workspace = getattr(record, "workspace", None)
        if workspace:
            self.entries[workspace].append(
                {
                    "level": record.levelname.lower(),
                    "message": record.getMessage(),
                    "attributes": dict(record.fields),
                }
            )


def cause_incident(app, workspace: str, cause: str) -> None:
    client = TestClient(app, headers={"X-Workspace": workspace})
    client.get("/work").raise_for_status()
    client.put("/fault", json={"fault": cause}).raise_for_status()
    client.get("/work")
    client.put("/fault", json={"fault": False}).raise_for_status()


def collect(per_cause: int = PER_CAUSE, services=tuple(PROFILES), causes=FAULTS) -> list[dict]:
    collector, log = Collector(), logging.getLogger("sentinel")
    level = log.level
    log.addHandler(collector)
    log.setLevel(logging.INFO)
    # The number says nothing about the cause.
    plan = [(service, cause) for service in services for cause in causes for _ in range(per_cause)]
    apps = {service: create_service(service) for service in services}
    try:
        with ThreadPoolExecutor(8) as light, ThreadPoolExecutor(1) as heavy:
            jobs = [
                (heavy if cause in HEAVY else light).submit(
                    cause_incident, apps[service], str(number), cause
                )
                for number, (service, cause) in enumerate(plan)
            ]
            for job in jobs:
                job.result()
    finally:
        log.removeHandler(collector)
        log.setLevel(level)
    return [
        {"service": service, "cause": cause, "logs": collector.entries[str(number)]}
        for number, (service, cause) in enumerate(plan)
    ]


def main() -> None:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    incidents = collect()
    FILE.write_text("".join(json.dumps(row) + "\n" for row in incidents), encoding="utf-8")
    print(f"{len(incidents)} incidents saved")


if __name__ == "__main__":
    main()
