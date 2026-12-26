"""Run with: python -m services.log_worker [--replay-since 2026-12-24T00:00:00+05:30]"""

import argparse
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from services.alerts import AlertStore
from services.inference import Analyst
from services.log_store import LogStore
from services.log_stream import TOPIC, LogWorker
from services.logs import configure_logging
from services.monitor import Monitor
from services.releases import load_active
from services.telemetry import export_logs_from_env


def moment(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("add a time zone, for example +05:30")
    return parsed


def main() -> None:
    parser = argparse.ArgumentParser(description="Store logs from Kafka")
    parser.add_argument("--replay-since", type=moment, help="store older logs again, then exit")
    options = parser.parse_args()
    servers = os.getenv("SENTINEL_KAFKA_SERVERS")
    if not servers:
        parser.error("SENTINEL_KAFKA_SERVERS is not set")
    configure_logging("log-worker")
    export_logs_from_env("log-worker")
    log = logging.getLogger("sentinel.stream")
    # The same limit and model as the API, so an alert does not depend on the way a log took.
    release, problem = load_active(Path(p) if (p := os.getenv("SENTINEL_MODELS")) else None)
    if problem:
        log.warning("cause model unavailable", extra={"fields": {"error": problem}})
    analyst = Analyst(int(os.getenv("LATENCY_MS", "500")), release.model if release else None)
    # Monitor creates the accounts table that LogStore checks workspaces against.
    monitor = Monitor(
        Path(os.getenv("SENTINEL_DB", "sentinel.db")),
        analyst.threshold,
        os.getenv("SENTINEL_DATABASE_URL") or None,
    )
    store = LogStore(monitor.engine, observe=AlertStore(monitor.engine, analyst).observe)
    worker = LogWorker(servers, store, os.getenv("SENTINEL_KAFKA_TOPIC") or TOPIC)
    try:
        if options.replay_since:
            added = worker.replay(options.replay_since)
            log.info("replay finished", extra={"fields": {"stored": added}})
        else:
            log.info("log worker started")
            worker.run(threading.Event())
    except KeyboardInterrupt:
        log.info("log worker stopped")
    finally:
        worker.close()
        monitor.engine.dispose()


if __name__ == "__main__":
    main()
