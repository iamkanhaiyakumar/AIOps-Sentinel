import json
import logging
import time
from datetime import UTC, datetime

from fastapi import FastAPI
from opentelemetry import trace
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("sentinel")


class JsonFormatter(logging.Formatter):
    """One JSON object per line, linked to the active trace when there is one."""

    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "service": self.service,
            "logger": record.name,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            entry["trace_id"] = trace.format_trace_id(context.trace_id)
            entry["span_id"] = trace.format_span_id(context.span_id)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


class RequestLog:
    """Log each request by route template, so ids, names and bodies stay out of logs."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        failed = False
        try:
            await self.app(scope, receive, capture)
        except Exception:
            failed = True
            raise
        finally:
            route = getattr(scope.get("route"), "path", None)
            if failed or status >= 500 or not (route or "").startswith("/health/"):
                level = logging.ERROR if failed or status >= 500 else logging.INFO
                fields = {
                    "method": scope["method"],
                    "route": route,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                }
                logger.log(level, "request", extra={"fields": fields}, exc_info=failed)


def log_requests(app: FastAPI) -> None:
    app.add_middleware(RequestLog)


def configure_logging(service: str) -> None:
    """Send all process logs to stderr as JSON. Call once per process, from its entry point."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server = logging.getLogger(name)
        server.handlers.clear()
        server.propagate = True
    # RequestLog replaces the access log, which would include raw paths.
    logging.getLogger("uvicorn.access").disabled = True
    # HTTPX logs every outgoing call, which the trace already records.
    logging.getLogger("httpx").setLevel(logging.WARNING)
