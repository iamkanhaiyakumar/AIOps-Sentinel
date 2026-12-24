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
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
)
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.demo_client import DemoClient, DemoUnavailable, Measurement, parse_urls
from services.faults import FAILING_FAULTS, SLOW_FAULTS, FaultChange
from services.locks import ProcessLocks, RedisLocks
from services.log_events import Level, LogEntry, Service, TraceId
from services.log_store import PAGE, LogStore
from services.log_stream import TOPIC, LogPublisher, StreamUnavailable
from services.logs import configure_logging, log_requests, logger
from services.monitor import SERVICES, Monitor
from services.telemetry import (
    export_logs_from_env,
    metrics_from_env,
    observe_app,
    provider_from_env,
)

MAX_BODY = 1024 * 1024


class Settings(BaseModel):
    database: Path = Path("sentinel.db")
    database_url: SecretStr | None = None
    redis_url: SecretStr | None = None
    kafka_servers: str | None = None
    kafka_topic: str = TOPIC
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
    stream = (
        LogPublisher(settings.kafka_servers, settings.kafka_topic)
        if settings.kafka_servers
        else None
    )
    redis = settings.redis_url
    locks = RedisLocks(redis.get_secret_value()) if redis else ProcessLocks()
    api.state.locks = locks
    demo = DemoClient(settings.demo_urls, tracing=tracing) if settings.demo_urls else None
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

    @api.exception_handler(StreamUnavailable)
    async def stream_down(request, exc):
        logger.error("kafka unavailable", extra={"fields": {"stage": str(exc)}})
        return JSONResponse({"detail": "Log stream unavailable"}, status_code=503)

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
    def simulate(service: str, body: FaultChange, user=Depends(current)):
        if user["role"] not in ("admin", "operator"):
            raise HTTPException(403, "Operator required")
        if service not in SERVICES:
            raise HTTPException(404, "Unknown service")
        tenant = user["tenant"]
        # Usernames and workspace ids stay out of telemetry.
        with tracer.start_as_current_span(
            "simulation.change",
            # Not which fault: traces may be used to train models.
            attributes={"sentinel.service": service, "sentinel.fault": bool(body.kind)},
        ) as span:
            # Fault, probe and record belong together: a slow probe must not reopen a service
            # that someone has restored in the meantime.
            with locks.hold(f"{tenant}:{service}"):
                if body.kind and store.has_other_incident(tenant, service, body.kind):
                    raise HTTPException(409, "Restore the service before changing the fault")
                if demo:
                    demo.set_fault(service, tenant, body.kind)
                    measured = demo.probe(service, tenant)
                else:
                    measured = Measurement(
                        SLOW_FAULTS.get(body.kind, SERVICES[service]),
                        failed=body.kind in FAILING_FAULTS,
                    )
                store.sample(service, measured.latency, tenant, measured.failed, body.kind)
            span.set_attribute("sentinel.latency_ms", measured.latency)
        return overview(user)

    @api.get("/api/incident-causes")
    def incident_causes(user=Depends(admin), limit: Annotated[int, Query(ge=1, le=1000)] = PAGE):
        return {"incidents": store.labelled_incidents(user["tenant"], limit)}

    # Outside /api, so the dashboard proxy never forwards it.
    @api.post("/ingest/logs", status_code=202, dependencies=[Depends(shipper)])
    def ingest(body: LogBatch):
        if stream:
            return {"queued": stream.publish(body.entries)}
        return {"stored": logs.add([entry.row() for entry in body.entries])}

    @api.get("/api/logs")
    def search_logs(
        user=Depends(current),
        service: Service | None = None,
        level: Level | None = None,
        contains: Annotated[str | None, Query(max_length=200, pattern=r"^[^\x00]*$")] = None,
        trace_id: Annotated[TraceId | None, Query()] = None,
        before: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=PAGE)] = PAGE,
        pattern: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    ):
        return logs.search(
            user["tenant"], service, level, contains, trace_id, before, limit, pattern
        )

    @api.get("/api/log-patterns")
    def log_patterns(user=Depends(current), limit: Annotated[int, Query(ge=1, le=PAGE)] = PAGE):
        return {"patterns": logs.top_patterns(user["tenant"], limit)}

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
                "kafka_servers": os.getenv("SENTINEL_KAFKA_SERVERS") or None,
                "kafka_topic": os.getenv("SENTINEL_KAFKA_TOPIC") or TOPIC,
                "secure_cookie": os.getenv("SENTINEL_SECURE_COOKIE", "false"),
                "demo_urls": parse_urls(demo_urls) if demo_urls else None,
                "ingest_token": os.getenv("SENTINEL_INGEST_TOKEN") or None,
                "threshold": os.getenv("LATENCY_MS", "500"),
            }
        ),
        provider_from_env("sentinel-api"),
        metrics_from_env("sentinel-api"),
    )
