"""Independent demo services. Each process serves one synthetic workload."""

import logging
import threading
import time
from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider
from pydantic import BaseModel, ConfigDict, StrictBool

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
FAULT_MS = 1820
SLOW_MS = 1000

Workspace = Annotated[str, Header(alias="X-Workspace", pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Fault(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fault: StrictBool


def create_service(
    name: str, tracing: TracerProvider | None = None, metrics: MeterProvider | None = None
) -> FastAPI:
    base = PROFILES[name]
    app = FastAPI(title=f"Demo {name}", version="0.1.0")
    # Faults are scoped to a workspace and held in memory: a restart clears them.
    faulty: set[str] = set()
    guard = threading.Lock()

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": "Invalid input"}, status_code=422)

    @app.get("/health/live")
    def live():
        return {"status": "ok", "service": name}

    @app.get("/work")
    def work(workspace: Workspace):
        with guard:
            slow = workspace in faulty
        started = time.perf_counter()
        time.sleep((FAULT_MS if slow else base) / 1000)
        elapsed = round((time.perf_counter() - started) * 1000)
        # Logs describe symptoms only. Naming the injected fault would leak labels to models.
        if elapsed >= SLOW_MS:
            level, message = logging.WARNING, "work exceeded its time budget"
        else:
            level, message = logging.INFO, "work completed"
        logger.log(
            level, message, extra={"workspace": workspace, "fields": {"duration_ms": elapsed}}
        )
        return {"service": name, "status": "completed"}

    @app.put("/fault")
    def fault(body: Fault, workspace: Workspace):
        with guard:
            (faulty.add if body.fault else faulty.discard)(workspace)
        return {"service": name, "fault": body.fault}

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
