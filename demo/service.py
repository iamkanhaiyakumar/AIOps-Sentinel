"""Independent demo services. Each process serves one synthetic workload."""

import hashlib
import logging
import socket
import threading
import time
from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider

from services.faults import SLOW_FAULTS, FaultChange
from services.log_shipper import ship_logs_from_env
from services.logs import configure_logging, log_requests, logger
from services.telemetry import (
    export_logs_from_env,
    metrics_from_env,
    observe_app,
    provider_from_env,
)

# Synthetic processing time in milliseconds while healthy.
PROFILES = {"Payments": 124, "Authentication": 62, "Users": 83}
FAULT_MS = SLOW_FAULTS["latency"]
SLOW_MS = 1000
MEGABYTE = 1024 * 1024

Workspace = Annotated[str, Header(alias="X-Workspace", pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class WorkFailed(Exception):
    """One unit of work failed. Carries what a real service would log and answer."""

    def __init__(self, status: int, message: str, reason: str):
        super().__init__(message)
        self.status = status
        self.reason = reason


def burn(seconds: float) -> None:
    """Keep one processor core busy.

    On a crowded machine this continues until 0.7 s of processor time was really used, but
    stays below the API's 5 second timeout.
    """
    block = bytes(256 * 1024)
    started, processor = time.perf_counter(), time.thread_time()
    while (elapsed := time.perf_counter() - started) < 4 and (
        elapsed < seconds or time.thread_time() - processor < 0.7
    ):
        hashlib.sha256(block).digest()


def call_dependency() -> None:
    """Connect to a port that is reserved but not listening, so the failure is real."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        try:
            socket.create_connection(reserved.getsockname(), timeout=0.3).close()
        except OSError as exc:
            raise WorkFailed(503, "connection to dependency failed", type(exc).__name__) from exc


def create_service(
    name: str, tracing: TracerProvider | None = None, metrics: MeterProvider | None = None
) -> FastAPI:
    base = PROFILES[name]
    app = FastAPI(title=f"Demo {name}", version="0.1.0")
    # Faults are scoped to a workspace and held in memory: a restart clears them.
    faults: dict[str, str] = {}
    guard = threading.Lock()
    # One large allocation at a time, however many requests arrive.
    allocation = threading.Lock()

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": "Invalid input"}, status_code=422)

    @app.get("/health/live")
    def live():
        return {"status": "ok", "service": name}

    def perform(kind: str | None, usage: dict[str, int]) -> None:
        """Do one unit of work with real symptoms, and record what it used."""
        # Healthy work spends 40% of its time in the database.
        query = SLOW_FAULTS["database"] if kind == "database" else base * 0.4
        time.sleep(query / 1000)
        usage["database_ms"] = round(query)
        rest = (SLOW_FAULTS[kind] if kind in ("latency", "cpu", "memory") else base) - base * 0.4
        if kind == "cpu":
            burn(rest / 1000)
        elif kind == "memory":
            with allocation:
                held = bytearray(64 * MEGABYTE)
                usage["memory_mb"] = len(held) // MEGABYTE
                time.sleep(rest / 1000)
                del held
        elif kind == "connection":
            call_dependency()
        elif kind == "error":
            raise WorkFailed(500, "unhandled error while processing work", "ValueError")
        else:
            time.sleep(max(rest, 0) / 1000)

    @app.get("/work")
    def work(workspace: Workspace):
        with guard:
            kind = faults.get(workspace)
        usage = {"database_ms": 0, "memory_mb": 0}
        started, processor = time.perf_counter(), time.thread_time()
        failure = None
        try:
            perform(kind, usage)
        except WorkFailed as exc:
            failure = exc
        elapsed = round((time.perf_counter() - started) * 1000)
        fields = {
            "duration_ms": elapsed,
            "cpu_ms": round((time.thread_time() - processor) * 1000),
            **usage,
        }
        # Logs describe symptoms only. Naming the injected fault would leak labels to models.
        if failure:
            level, message = logging.ERROR, str(failure)
            fields["error"] = failure.reason
        elif elapsed >= SLOW_MS:
            level, message = logging.WARNING, "work exceeded its time budget"
        else:
            level, message = logging.INFO, "work completed"
        logger.log(level, message, extra={"workspace": workspace, "fields": fields})
        if failure:
            return JSONResponse({"service": name, "status": "failed"}, status_code=failure.status)
        return {"service": name, "status": "completed"}

    @app.get("/fault")
    def current_fault(workspace: Workspace):
        """For the sandbox control only, which has to know what it changes."""
        with guard:
            return {"service": name, "fault": faults.get(workspace)}

    @app.put("/fault")
    def fault(body: FaultChange, workspace: Workspace):
        with guard:
            if body.kind:
                faults[workspace] = body.kind
            else:
                faults.pop(workspace, None)
        return {"service": name, "fault": body.kind}

    log_requests(app)
    observe_app(app, tracing, metrics)
    return app


def run_service(name: str) -> FastAPI:
    process = f"demo-{name.lower()}"
    configure_logging(process)
    export_logs_from_env(process)
    ship_logs_from_env(name)
    return create_service(name, provider_from_env(process), metrics_from_env(process))


def payments() -> FastAPI:
    return run_service("Payments")


def authentication() -> FastAPI:
    return run_service("Authentication")


def users() -> FastAPI:
    return run_service("Users")
