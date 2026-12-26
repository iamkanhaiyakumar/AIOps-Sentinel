import hmac
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi import Path as PathParam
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

from services import drift
from services.agents import InvestigationAgent, KnowledgeAgent
from services.alerts import AlertStore
from services.demo_client import DemoClient, DemoUnavailable, parse_urls
from services.document_text import DocumentError
from services.documents import DocumentStore, TooManyDocuments
from services.embeddings import Embedder, Reranker
from services.faults import FaultChange
from services.inference import Analyst, Verdict
from services.investigations import Investigations
from services.knowledge import Knowledge, KnowledgeIndex, connect
from services.locks import ProcessLocks, RedisLocks
from services.log_events import Attributes, Level, LogEntry, Service, TraceId
from services.log_store import PAGE, LogStore
from services.log_stream import TOPIC, LogPublisher, StreamUnavailable
from services.logs import configure_logging, log_requests, logger
from services.metrics import BUCKETS, Metrics, period
from services.monitor import SERVICES, Monitor
from services.releases import Releases, load_active
from services.remediation import NotOpen, Remediations
from services.sandbox import Sandbox
from services.supervisor import RemediationAgent, Supervisor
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
    models: Path | None = None
    embedder: Path | None = None
    reranker: Path | None = None
    # A server, or a folder for a single local process.
    qdrant_url: str | None = None
    qdrant_key: SecretStr | None = None
    qdrant_path: Path | None = None
    qdrant_name: str = "knowledge"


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


class LogSample(BaseModel):
    """One log to judge. It is not stored."""

    model_config = ConfigDict(extra="forbid")
    level: Level
    message: str = Field(min_length=1, max_length=2000)
    attributes: Attributes = {}


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=500, pattern=r"^[^\x00]*$")
    limit: int = Field(default=5, ge=1, le=10)


# Drift is judged on the latest logs of one day.
DRIFT_HOURS = 24
DRIFT_LOGS = 1000

# Metrics cover up to one day.
Minutes = Annotated[int, Query(ge=5, le=1440)]
SearchText = Annotated[str | None, Query(max_length=200, pattern=r"^[^\x00]*$")]
SearchId = Annotated[int | None, Query(ge=1, le=2**31 - 1)]
Moment = Annotated[int | None, Query(ge=0, le=2**53)]

RowId = Annotated[int, PathParam(ge=1, le=2**31 - 1)]


def answer(verdict: Verdict, analyst: Analyst) -> dict:
    """What the rules decided, and apart from it what the observed model would have said."""
    active, *observed = analyst.methods()
    return {
        "anomaly": verdict.symptom is not None,
        "symptom": verdict.symptom,
        "cause": verdict.cause,
        "reason": verdict.reason,
        "method": active["version"],
        "observation": {
            "cause": verdict.observed_cause,
            "confidence": verdict.observed_confidence,
            "method": observed[0]["version"],
        }
        if observed and verdict.observed_cause
        else None,
    }


def knowledge_index(settings: Settings) -> KnowledgeIndex | None:
    """Search by meaning is optional. Without it, documents are found by their words."""
    if not settings.embedder or not (settings.qdrant_url or settings.qdrant_path):
        return None
    key = settings.qdrant_key
    try:
        embedder = Embedder(settings.embedder)
        client = connect(
            settings.qdrant_url, key.get_secret_value() if key else None, settings.qdrant_path
        )
    except Exception as exc:
        # Such as a missing model file, or a folder that another process uses.
        logger.warning(
            "knowledge search unavailable", extra={"fields": {"error": type(exc).__name__}}
        )
        return None
    return KnowledgeIndex(client, embedder, settings.qdrant_name)


def reranking_model(settings: Settings) -> Reranker | None:
    if not settings.reranker:
        return None
    try:
        return Reranker(settings.reranker)
    except OSError as exc:
        reason = type(exc).__name__
        logger.warning("reranking unavailable", extra={"fields": {"error": reason}})
        return None


def create_app(
    settings: Settings,
    tracing: TracerProvider | None = None,
    metrics: MeterProvider | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def running(app: FastAPI):
        knowledge.start()
        yield
        knowledge.stop()

    api = FastAPI(title="AIOps Sentinel", version="0.2.0", lifespan=running)
    url = settings.database_url
    store = Monitor(settings.database, settings.threshold, url.get_secret_value() if url else None)
    release, problem = load_active(settings.models)
    if problem:
        logger.warning("cause model unavailable", extra={"fields": {"error": problem}})
    analyst = Analyst(settings.threshold, release.model if release else None)
    alerts = AlertStore(store.engine, analyst)
    api.state.alerts = alerts
    logs = LogStore(store.engine, observe=alerts.observe)
    numbers = Metrics(logs, analyst)
    documents = DocumentStore(store.engine)
    knowledge = Knowledge(documents, knowledge_index(settings), reranking_model(settings))
    api.state.knowledge = knowledge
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
    sandbox = Sandbox(store, locks, demo)
    remediations = Remediations(store.engine, alerts, sandbox)
    api.state.remediations = remediations
    supervisor = Supervisor(
        InvestigationAgent(logs, analyst), KnowledgeAgent(knowledge), RemediationAgent(remediations)
    )
    investigations = Investigations(store.engine, alerts, supervisor)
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

    @api.exception_handler(NotOpen)
    async def not_open(request, exc):
        return JSONResponse({"detail": "The proposal is no longer open"}, status_code=409)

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

    def operator(user=Depends(current)):
        if user["role"] not in ("admin", "operator"):
            raise HTTPException(403, "Operator required")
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
    def simulate(service: str, body: FaultChange, user=Depends(operator)):
        if service not in SERVICES:
            raise HTTPException(404, "Unknown service")
        tenant = user["tenant"]
        # Usernames and workspace ids stay out of telemetry.
        with tracer.start_as_current_span(
            "simulation.change",
            # Not which fault: traces may be used to train models.
            attributes={"sentinel.service": service, "sentinel.fault": bool(body.kind)},
        ) as span:
            with sandbox.hold(tenant, service):
                if body.kind and store.has_other_incident(tenant, service, body.kind):
                    raise HTTPException(409, "Restore the service before changing the fault")
                sandbox.set(tenant, service, body.kind)
                measured = sandbox.measure(tenant, service, body.kind)
            span.set_attribute("sentinel.latency_ms", measured.latency)
        return overview(user)

    @api.post("/api/checks/{service}")
    def check(service: str, user=Depends(operator)):
        """Do one unit of work now, so that there is something to measure."""
        if service not in SERVICES:
            raise HTTPException(404, "Unknown service")
        measured = sandbox.check(user["tenant"], service)
        return {"service": service, "latency": measured.latency, "failed": measured.failed}

    @api.get("/api/incident-causes")
    def incident_causes(user=Depends(admin), limit: Annotated[int, Query(ge=1, le=1000)] = PAGE):
        return {"incidents": store.labelled_incidents(user["tenant"], limit)}

    @api.get("/api/inference")
    def inference(user=Depends(current)):
        return {"methods": analyst.methods()}

    @api.post("/api/inference")
    def judge(body: LogSample, user=Depends(current)):
        return answer(analyst.judge(body.level, body.message, body.attributes), analyst)

    @api.get("/api/models")
    def model_versions(user=Depends(current)):
        """The version in use and all others. Selecting one is left to the operator's console."""
        rows, selected = [], None
        if settings.models:
            releases = Releases(settings.models)
            try:
                rows = releases.summaries()
                selected = releases.selected()
            except (OSError, ValueError) as exc:
                logger.warning(
                    "model selection unreadable", extra={"fields": {"error": type(exc).__name__}}
                )
        running = analyst.model.version if analyst.model else None
        return {
            "running": running,
            "restart_needed": selected not in (None, running),
            "role": "observation",
            "versions": rows,
        }

    @api.get("/api/models/drift")
    def model_drift(user=Depends(current)):
        if not release:
            return {"version": None, "hours": DRIFT_HOURS, "status": "unknown"} | {
                "logs": 0,
                "checks": [],
            }
        since = round((time.time() - DRIFT_HOURS * 3600) * 1000)
        seen = logs.recent(user["tenant"], since, DRIFT_LOGS)
        return {
            "version": release.manifest.version,
            "hours": DRIFT_HOURS,
            **drift.check(release.manifest.reference, analyst, seen),
        }

    @api.get("/api/incidents/{number}/analysis")
    def analysis(number: RowId, user=Depends(current)):
        incident = store.incident(user["tenant"], number)
        if not incident:
            raise HTTPException(404, "Incident unavailable")
        # The work that opened the incident was logged shortly before.
        opened = incident["opened_ms"]
        end = ((incident["resolved"] or int(time.time())) + 1) * 1000
        seen = logs.between(user["tenant"], incident["service"], opened - 10_000, end)
        found = analyst.explain(seen, opened)
        verdict, evidence = found or (Verdict(reason="No logs show the problem"), None)
        return {
            "incident": number,
            "service": incident["service"],
            **answer(verdict, analyst),
            "evidence": evidence,
        }

    @api.get("/api/alerts")
    def list_alerts(
        user=Depends(current),
        limit: Annotated[int, Query(ge=1, le=PAGE)] = 20,
        only_open: bool = False,
    ):
        return {"alerts": alerts.recent(user["tenant"], limit, only_open)}

    @api.post("/api/alerts/{number}/acknowledge", status_code=204)
    def acknowledge(number: RowId, user=Depends(operator)):
        if not alerts.acknowledge(user["tenant"], number, user["username"]):
            raise HTTPException(404, "No open alert")

    @api.post("/api/alerts/{number}/resolve", status_code=204)
    def resolve(number: RowId, user=Depends(operator)):
        if not alerts.resolve(user["tenant"], number, user["username"]):
            raise HTTPException(404, "No open alert")

    @api.post("/api/alerts/{number}/investigation")
    def investigate(number: RowId, user=Depends(operator)):
        """Let the agents look into an alert. They may propose an action but never run one."""
        tenant = user["tenant"]
        # One at a time per workspace: an investigation keeps a processor busy for a moment.
        with locks.hold(f"{tenant}:investigation"):
            report = investigations.run(tenant, number, user["username"])
        if not report:
            raise HTTPException(404, "Alert unavailable")
        return report | {"remediation": remediations.of_alert(tenant, number)}

    @api.get("/api/alerts/{number}/investigation")
    def investigation(number: RowId, user=Depends(current)):
        report = investigations.get(user["tenant"], number)
        if not report:
            raise HTTPException(404, "Not investigated")
        return report | {"remediation": remediations.of_alert(user["tenant"], number)}

    @api.get("/api/remediations")
    def list_remediations(user=Depends(current)):
        return {"remediations": remediations.recent(user["tenant"])}

    def decided(proposal: dict | None) -> dict:
        if not proposal:
            raise HTTPException(404, "Proposal unavailable")
        return proposal

    @api.post("/api/remediations/{number}/approve")
    def approve(number: RowId, user=Depends(operator)):
        """The approval of a person. Only this runs an action."""
        with tracer.start_as_current_span("remediation.run") as span:
            done = decided(remediations.approve(user["tenant"], number, user["username"]))
            span.set_attribute("sentinel.service", done["service"])
            span.set_attribute("sentinel.remediation", done["status"])
        return done

    @api.post("/api/remediations/{number}/reject")
    def reject(number: RowId, user=Depends(operator)):
        return decided(remediations.reject(user["tenant"], number, user["username"]))

    @api.get("/api/documents")
    def list_documents(user=Depends(current)):
        return knowledge.overview(user["tenant"])

    @api.post("/api/documents", status_code=201)
    def add_document(file: UploadFile, user=Depends(operator)):
        try:
            added = documents.add(
                user["tenant"], file.filename or "", file.file.read(), user["username"]
            )
        except DocumentError as exc:
            raise HTTPException(422, str(exc)) from None
        except TooManyDocuments:
            raise HTTPException(409, "Delete a document before adding another") from None
        knowledge.changed()
        return added

    @api.post("/api/documents/starter")
    def add_starter_documents(user=Depends(operator)):
        try:
            added = documents.add_starters(user["tenant"], user["username"])
        except TooManyDocuments:
            raise HTTPException(409, "Delete a document before adding another") from None
        knowledge.changed()
        return {"added": added}

    # A question can be private, so it is not part of the address.
    @api.post("/api/documents/search")
    def search_documents(body: Question, user=Depends(current)):
        return knowledge.search(user["tenant"], body.question, body.limit)

    @api.get("/api/documents/{number}")
    def read_document(number: RowId, user=Depends(current)):
        found = documents.get(user["tenant"], number)
        if not found:
            raise HTTPException(404, "Document unavailable")
        return found

    @api.delete("/api/documents/{number}", status_code=204)
    def delete_document(number: RowId, user=Depends(admin)):
        if not documents.delete(user["tenant"], number):
            raise HTTPException(404, "Document unavailable")
        knowledge.changed()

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
        contains: SearchText = None,
        trace_id: Annotated[TraceId | None, Query()] = None,
        before: SearchId = None,
        limit: Annotated[int, Query(ge=1, le=PAGE)] = PAGE,
        pattern: SearchId = None,
        since: Moment = None,
        until: Moment = None,
    ):
        return logs.search(
            user["tenant"],
            limit,
            service=service,
            level=level,
            contains=contains,
            trace=trace_id,
            before=before,
            pattern=pattern,
            since=since,
            until=until,
        )

    @api.get("/api/logs/histogram")
    def log_histogram(
        user=Depends(current),
        minutes: Minutes = 60,
        service: Service | None = None,
        level: Level | None = None,
        contains: SearchText = None,
        trace_id: Annotated[TraceId | None, Query()] = None,
        pattern: SearchId = None,
    ):
        start, step = period(minutes, round(time.time() * 1000))
        points = logs.histogram(
            user["tenant"],
            start,
            step,
            BUCKETS,
            service=service,
            level=level,
            contains=contains,
            trace=trace_id,
            pattern=pattern,
        )
        return {"start": start, "step": step, "points": points}

    @api.get("/api/metrics")
    def service_metrics(user=Depends(current), minutes: Minutes = 60):
        return numbers.series(user["tenant"], minutes)

    @api.get("/api/service-map")
    def service_map(user=Depends(current), minutes: Minutes = 60):
        return numbers.connections(user["tenant"], minutes)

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
                "models": os.getenv("SENTINEL_MODELS") or None,
                "embedder": os.getenv("SENTINEL_EMBEDDER") or None,
                "reranker": os.getenv("SENTINEL_RERANKER") or None,
                "qdrant_url": os.getenv("SENTINEL_QDRANT_URL") or None,
                "qdrant_key": os.getenv("SENTINEL_QDRANT_KEY") or None,
                "qdrant_path": os.getenv("SENTINEL_QDRANT_PATH") or None,
                "ingest_token": os.getenv("SENTINEL_INGEST_TOKEN") or None,
                "threshold": os.getenv("LATENCY_MS", "500"),
            }
        ),
        provider_from_env("sentinel-api"),
        metrics_from_env("sentinel-api"),
    )
