import os
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.demo_client import DemoClient, DemoUnavailable, parse_urls
from services.logs import configure_logging, log_requests, logger
from services.monitor import SERVICES, Monitor
from services.telemetry import provider_from_env, trace_app


class Settings(BaseModel):
    database: Path = Path("sentinel.db")
    database_url: SecretStr | None = None
    threshold: int = Field(default=500, ge=150, le=1500)
    secure_cookie: bool = False
    demo_urls: dict[str, str] | None = None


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


def create_app(settings: Settings, tracing: TracerProvider | None = None) -> FastAPI:
    api = FastAPI(title="AIOps Sentinel", version="0.2.0")
    url = settings.database_url
    store = Monitor(settings.database, settings.threshold, url.get_secret_value() if url else None)
    api.state.store = store
    demo = DemoClient(settings.demo_urls, tracing=tracing) if settings.demo_urls else None
    tracer = (tracing or trace.NoOpTracerProvider()).get_tracer("sentinel.api")

    @api.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and (
            request.headers.get("x-sentinel") != "1"
            or request.headers.get("sec-fetch-site", "same-origin") == "cross-site"
        ):
            return JSONResponse({"detail": "Invalid request origin"}, status_code=403)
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

    @api.get("/health/live")
    def live():
        return {"status": "ok"}

    @api.get("/health/ready")
    def ready():
        store.snapshot("health")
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

    log_requests(api)
    trace_app(api, tracing)
    return api


def factory():
    configure_logging("sentinel-api")
    demo_urls = os.getenv("SENTINEL_DEMO_URLS")
    return create_app(
        Settings.model_validate(
            {
                "database": os.getenv("SENTINEL_DB", "sentinel.db"),
                "database_url": os.getenv("SENTINEL_DATABASE_URL") or None,
                "secure_cookie": os.getenv("SENTINEL_SECURE_COOKIE", "false"),
                "demo_urls": parse_urls(demo_urls) if demo_urls else None,
                "threshold": os.getenv("LATENCY_MS", "500"),
            }
        ),
        provider_from_env("sentinel-api"),
    )
