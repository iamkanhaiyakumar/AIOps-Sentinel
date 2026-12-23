import hmac
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
)
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.demo_client import DemoClient, DemoUnavailable, parse_urls
from services.locks import ProcessLocks, RedisLocks
from services.log_store import PAGE, LogStore
from services.logs import configure_logging, log_requests, logger
from services.monitor import SERVICES, Monitor
from services.telemetry import (
    export_logs_from_env,
    metrics_from_env,
    observe_app,
    provider_from_env,
)

MAX_BODY = 1024 * 1024
Service = Literal["Payments", "Authentication", "Users"]
Level = Literal["debug", "info", "warning", "error", "critical"]
TraceId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Settings(BaseModel):
    database: Path = Path("sentinel.db")
    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    threshold: int = Field(default=500, ge=150, le=1500)
    secure_cookie: bool = False
    demo_urls: dict[str, str] | None = None
    ingest_token: SecretStr | None = Field(default=None, min_length=32)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,48}$")
    password: SecretStr = Field(min_length=12, max_length=128)


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["viewer", "operator"]


class Member(Credentials, Role):
    pass


class Simulation(BaseModel):
    fault: StrictBool


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    workspace: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    service: Service
    level: Level
    message: str = Field(min_length=1, max_length=2000)
    time: AwareDatetime
    trace_id: TraceId | None = None
    attributes: dict[
        Annotated[str, Field(max_length=64)],
        bool
        | int
        | Annotated[float, Field(allow_inf_nan=False)]
        | Annotated[str, Field(max_length=500)]
        | None,
    ] = Field(default={}, max_length=20)

    @field_validator("message")
    @classmethod
    def printable(cls, value: str) -> str:
        # PostgreSQL text cannot hold NUL.
        return value.replace("\x00", "\ufffd")


class LogBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[LogEntry] = Field(min_length=1, max_length=100)


def create_app(
    settings: Settings,
    tracing: TracerProvider | None = None,
    metrics: MeterProvider | None = None,
) -> FastAPI:
    api = FastAPI(title="AIOps Sentinel", version="0.2.0")
    url = settings.database_url
    store = Monitor(settings.database, settings.threshold, url.get_secret_value() if url else None)
    logs = LogStore(store.engine)
    api.state.store = store
    api.state.logs = logs
    redis = settings.redis_url
    locks = RedisLocks(redis.get_secret_value()) if redis else ProcessLocks()
    api.state.locks = locks
    demo = (
        DemoClient(settings.demo_urls, tracing=tracing, locks=locks) if settings.demo_urls else None
    )
    tracer = (tracing or trace.NoOpTracerProvider()).get_tracer("sentinel.api")

    @api.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and (
            request.headers.get("x-sentinel") != "1"
            or request.headers.get("sec-fetch-site", "same-origin") == "cross-site"
        ):
            return JSONResponse({"detail": "Invalid request origin"}, status_code=403)
        if "transfer-encoding" in request.headers:
            return JSONResponse({"detail": "Content-Length required"}, status_code=411)
        if int(request.headers.get("content-length", 0)) > MAX_BODY:
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid input"}, status_code=422)

    @api.exception_handler(SQLAlchemyError)
    async def unavailable(request, exc):
        # The type only: driver messages can contain connection details.
        logger.error("storage unavailable", extra={"fields": {"error": type(exc).__name__}})
        return JSONResponse({"detail": "Storage unavailable"}, status_code=503)

    @api.exception_handler(RedisError)
    async def coordination_down(request, exc):
        logger.error("redis unavailable", extra={"fields": {"error": type(exc).__name__}})
        return JSONResponse({"detail": "Coordination unavailable"}, status_code=503)

    @api.exception_handler(DemoUnavailable)
    async def demo_down(request, exc):
        logger.warning("demo service unavailable", extra={"fields": {"demo_service": str(exc)}})
        return JSONResponse({"detail": f"Demo service {exc} unavailable"}, status_code=502)

    def current(request: Request):
        user = store.identity(request.cookies.get("sentinel", ""))
        if not user:
            raise HTTPException(401, "Sign in required")
        return user

    def admin(user=Depends(current)):
        if user["role"] != "admin":
            raise HTTPException(403, "Admin required")
        return user

    def add(body: Credentials, tenant: str, role: str):
        try:
            store.create_user(body.username.lower(), body.password.get_secret_value(), tenant, role)
        except IntegrityError:
            raise HTTPException(409, "Username unavailable") from None

    def shipper(authorization: Annotated[str, Header()] = ""):
        token = settings.ingest_token
        expected = "Bearer " + token.get_secret_value() if token else ""
        if not token or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(401, "Ingestion token required")

    @api.get("/health/live")
    def live():
        return {"status": "ok"}

    @api.get("/health/ready")
    def ready():
        store.snapshot("health")
        locks.check()
        return {"status": "ready"}

    @api.post("/api/auth/login")
    def login(body: Credentials, response: Response):
        token = store.login(body.username.lower(), body.password.get_secret_value())
        if not token:
            raise HTTPException(401, "Invalid username or password")
        response.set_cookie(
            "sentinel",
            token,
            httponly=True,
            secure=settings.secure_cookie,
            samesite="strict",
            max_age=28800,
            path="/api",
        )
        return store.identity(token)

    @api.post("/api/auth/signup", status_code=201)
    def signup(body: Credentials, response: Response):
        add(body, uuid4().hex, "admin")
        return login(body, response)

    @api.get("/api/auth/me")
    def me(user=Depends(current)):
        return user

    @api.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response):
        store.logout(request.cookies.get("sentinel", ""))
        response.delete_cookie("sentinel", path="/api")

    @api.get("/api/members")
    def members(user=Depends(admin)):
        return store.members(user["tenant"])

    @api.post("/api/members", status_code=201)
    def invite(body: Member, user=Depends(admin)):
        add(body, user["tenant"], body.role)
        return members(user)

    @api.patch("/api/members/{uid}")
    def change(uid: str, body: Role, user=Depends(admin)):
        if not store.change_role(user["tenant"], uid, body.role):
            raise HTTPException(404, "Member unavailable")
        return members(user)

    @api.get("/api/overview")
    def overview(user=Depends(current)):
        return {**store.snapshot(user["tenant"]), "source": "measured" if demo else "simulated"}

    @api.put("/api/simulation/{service}")
    def simulate(service: str, body: Simulation, user=Depends(current)):
        if user["role"] not in ("admin", "operator"):
            raise HTTPException(403, "Operator required")
        if service not in SERVICES:
            raise HTTPException(404, "Unknown service")
        tenant = user["tenant"]
        # Usernames and workspace ids stay out of telemetry.
        with tracer.start_as_current_span(
            "simulation.change",
            attributes={"sentinel.service": service, "sentinel.fault": body.fault},
        ) as span:
            if demo:
                with demo.lock(service, tenant):
                    demo.set_fault(service, tenant, body.fault)
                    latency = demo.probe(service, tenant)
                    store.sample(service, latency, tenant)
            else:
                latency = 1820 if body.fault else SERVICES[service]
                store.sample(service, latency, tenant)
            span.set_attribute("sentinel.latency_ms", latency)
        return overview(user)

    # Outside /api, so the dashboard proxy never forwards it.
    @api.post("/ingest/logs", status_code=202, dependencies=[Depends(shipper)])
    def ingest(body: LogBatch):
        added = logs.add(
            [
                {
                    "id": entry.id,
                    "tenant": entry.workspace,
                    "service": entry.service,
                    "level": entry.level,
                    "message": entry.message,
                    "trace": entry.trace_id,
                    "attributes": entry.attributes,
                    "at": round(entry.time.timestamp() * 1000),
                }
                for entry in body.entries
            ]
        )
        return {"stored": added}

    @api.get("/api/logs")
    def search_logs(
        user=Depends(current),
        service: Service | None = None,
        level: Level | None = None,
        contains: Annotated[str | None, Query(max_length=200, pattern=r"^[^\x00]*$")] = None,
        trace_id: Annotated[TraceId | None, Query()] = None,
        before: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=PAGE)] = PAGE,
    ):
        return logs.search(user["tenant"], service, level, contains, trace_id, before, limit)

    log_requests(api)
    observe_app(api, tracing, metrics)
    return api


def factory():
    configure_logging("sentinel-api")
    export_logs_from_env("sentinel-api")
    demo_urls = os.getenv("SENTINEL_DEMO_URLS")
    return create_app(
        Settings.model_validate(
            {
                "database": os.getenv("SENTINEL_DB", "sentinel.db"),
                "database_url": os.getenv("SENTINEL_DATABASE_URL") or None,
                "redis_url": os.getenv("SENTINEL_REDIS_URL") or None,
                "secure_cookie": os.getenv("SENTINEL_SECURE_COOKIE", "false"),
                "demo_urls": parse_urls(demo_urls) if demo_urls else None,
                "ingest_token": os.getenv("SENTINEL_INGEST_TOKEN") or None,
                "threshold": os.getenv("LATENCY_MS", "500"),
            }
        ),
        provider_from_env("sentinel-api"),
        metrics_from_env("sentinel-api"),
    )
