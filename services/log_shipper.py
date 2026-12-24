import logging
import os
import queue
import threading
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from opentelemetry import trace

BATCH = 100


class LogShipper(logging.Handler):
    """Send workspace logs to the API in the background, without slowing the service down.

    Only records with a workspace are sent. A batch is retried until the API takes it, and
    ids let the API skip repeats. When the buffer is full, new entries are dropped and counted.
    """

    def __init__(
        self, url: str, token: str, service: str, capacity: int = 2000, interval: float = 1
    ):
        super().__init__()
        self.url = url.rstrip("/") + "/ingest/logs"
        self.service = service
        self.interval = interval
        self.dropped = 0
        self.http = httpx.Client(
            # Longer than the API waits for Kafka, so a slow batch is not sent twice.
            timeout=20,
            trust_env=False,
            headers={"X-Sentinel": "1", "Authorization": "Bearer " + token},
        )
        self.buffer: queue.Queue[dict] = queue.Queue(capacity)
        self.pending: list[dict] = []
        self.sending = threading.Lock()
        self.stopping = threading.Event()
        self.failing = False
        self.thread = threading.Thread(target=self._run, name="log-shipper", daemon=True)
        self.thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        workspace = getattr(record, "workspace", None)
        if not workspace:
            return
        context = trace.get_current_span().get_span_context()
        entry = {
            "id": uuid4().hex,
            "workspace": workspace,
            "service": self.service,
            "level": record.levelname.lower(),
            "message": record.getMessage()[:2000] or "(empty)",
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "trace_id": trace.format_trace_id(context.trace_id) if context.is_valid else None,
            "attributes": getattr(record, "fields", {}),
        }
        try:
            self.buffer.put_nowait(entry)
        except queue.Full:
            self.dropped += 1

    def flush(self) -> None:
        """Try to send everything buffered so far. Stops at the first failure."""
        with self.sending:
            while True:
                while len(self.pending) < BATCH and not self.buffer.empty():
                    self.pending.append(self.buffer.get_nowait())
                if not self.pending or not self._send():
                    return
                self.pending = []

    def _send(self) -> bool:
        log = logging.getLogger("sentinel.shipper")
        try:
            response = self.http.post(self.url, json={"entries": self.pending})
        except httpx.HTTPError as exc:
            reason = type(exc).__name__
        else:
            if response.is_success:
                if self.failing:
                    log.info("log delivery recovered", extra={"fields": {"dropped": self.dropped}})
                self.failing = False
                return True
            if response.status_code in (413, 422):
                # Resending the same invalid batch would block every later one.
                self.dropped += len(self.pending)
                log.error("log batch rejected", extra={"fields": {"status": response.status_code}})
                return True
            reason = str(response.status_code)
        if not self.failing:
            log.warning("log delivery failing", extra={"fields": {"reason": reason}})
        self.failing = True
        return False

    def _run(self) -> None:
        while not self.stopping.wait(self.interval):
            self.flush()

    def close(self) -> None:
        if not self.stopping.is_set():
            self.stopping.set()
            self.thread.join(6)
            self.flush()
            self.http.close()
        super().close()


def ship_logs_from_env(service: str) -> LogShipper | None:
    """Attach a shipper to this process when an ingestion address and token are set."""
    url, token = os.getenv("SENTINEL_INGEST_URL"), os.getenv("SENTINEL_INGEST_TOKEN")
    if not url or not token:
        return None
    shipper = LogShipper(url, token, service)
    logging.getLogger("sentinel").addHandler(shipper)
    return shipper
