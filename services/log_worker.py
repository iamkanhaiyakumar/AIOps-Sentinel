"""Run with: python -m services.log_worker [--replay-since 2026-12-24T00:00:00+05:30]"""

import argparse
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from services.log_store import LogStore
from services.log_stream import TOPIC, LogWorker
from services.logs import configure_logging
from services.monitor import Monitor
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
    # Monitor creates the accounts table that LogStore checks workspaces against.
    monitor = Monitor(
        Path(os.getenv("SENTINEL_DB", "sentinel.db")),
        500,
        os.getenv("SENTINEL_DATABASE_URL") or None,
    )
    worker = LogWorker(
        servers, LogStore(monitor.engine), os.getenv("SENTINEL_KAFKA_TOPIC") or TOPIC
    )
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
