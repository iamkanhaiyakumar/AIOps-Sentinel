# AIOps Sentinel • V1 plan

The 24–31 December 2026 sprint targets a tested observability and incident investigation product. Each day maps to seven items in TASKS.md. Keep local development free. Release and cloud spending require a separate decision.

## Current contract
Next.js proxies requests to FastAPI. GET /api/overview returns threshold in milliseconds, services and up to 50 incidents (active first). PUT /api/simulation/{service} accepts a fault name, true or false (see Fault simulator). Supported services are Payments, Authentication and Users. Unknown services return 404 and invalid values return 422. Unix timestamps use seconds. GET /health/live checks the process and /health/ready reads storage.
PostgreSQL or SQLite and a partial unique index keep a single open incident per service across restarts. Without demo services, samples are fixed. No external system is touched.

## Demo services
SENTINEL_DEMO_URLS switches the API from fixed samples to measured latency; GET /api/overview reports which one in source ("simulated" or "measured"). A simulation change sets the fault on the demo service, times one GET /work round trip and records it. Faults are scoped by an X-Workspace header so tenants stay isolated. Fault, probe and record run under a lock per tenant and service, because a slow faulty probe could otherwise reopen an incident after recovery. The lock is in process by default, so run one API worker unless SENTINEL_REDIS_URL is set. If a demo service fails, the API returns 502 and records nothing. Demo services have no authentication and must stay on loopback.

## Docker, PostgreSQL and Redis
docker-compose.yml runs PostgreSQL 16 and Redis 7 on loopback with memory limits. PostgreSQL uses host port 5433, because 5432 is often taken by an installed server. The local Redis has no password and must stay on loopback.

With SENTINEL_REDIS_URL, services/locks.py keeps the simulation lock in Redis, so several API processes can share a workspace. A lock expires after 30 seconds in case its holder dies; a change takes at most two 5 second demo calls. If Redis is down, simulation changes and /health/ready return 503, while sign-in and reads keep working. Redis holds no lasting data, so it writes nothing to disk. Sessions stay in PostgreSQL.

Table creation runs under a PostgreSQL advisory lock, because two processes starting on an empty database could otherwise collide. Connections time out after 10 seconds, so an unavailable database gives 503 instead of a hanging request.

## Fault simulator
services/faults.py defines six faults. PUT /api/simulation/{service} takes one by name; `true` still means latency and `false` restores the service. Each one produces real symptoms in the demo service:

| Fault | What happens | What the log shows |
|---|---|---|
| latency | Work waits 1.8 s | High duration only |
| cpu | One core stays busy | High cpu_ms |
| memory | 64 MB is held during slow work | High memory_mb |
| database | The database step takes 1.9 s (a timed wait; there is no real query) | High database_ms |
| connection | A real connection attempt fails, work answers 503 | Dependency error |
| error | Work answers 500 | Unhandled error |

An incident opens when work is slow or fails, and its symptom says which. Without demo services the API uses fixed values instead.

The injected fault is stored in incident_causes as the true cause of the incident it opened. It is kept out of logs, traces and the overview, so models cannot read the answer. GET /api/incident-causes returns labelled incidents to workspace admins, for training and evaluation. An open incident keeps its cause: changing to another fault returns 409 until the service is restored. Incidents from before this feature, or opened without a fault, have no cause and are left out.

## Tracing
services/telemetry.py builds one tracer provider per process and passes it in explicitly, so tests stay isolated. FastAPI and HTTPX instrumentation carry the W3C traceparent header from the API to the demo services. A simulation.change span records the service, fault and latency. Usernames, workspace ids, cookies and request bodies are not recorded; member URLs contain an opaque account id. Health checks are excluded. Local trace files use a synchronous exporter and are for development only; OTLP export is batched.

## OpenTelemetry Collector
infrastructure/otel/collector.yaml receives OTLP over HTTP on loopback. With OTEL_EXPORTER_OTLP_ENDPOINT set, the API and demo services send it three signals: traces, request metrics every 10 seconds, and the same process log fields that go to stderr. Workspace ids are not sent. Request metrics keep only method, status and route template, because the default labels include the Host header, which callers control.

The Collector writes traces and logs to rotating files in the Git-ignored .local-telemetry folder and offers metrics on port 8889 for Prometheus (task 10). It is separate from POST /ingest/logs, which stores workspace logs for the dashboard. The Collector has no authentication and must stay on loopback.

If the Collector is down, requests are not affected. Exports are retried for about 10 seconds and then dropped, and stopping a process can take about 10 seconds longer.

Each process has a random service.instance.id, which Prometheus shows as `instance`. Without it, two API processes report the same series and overwrite each other's counts. A restart starts a new instance; rules and panels add instances together by service.

tests/integration/test_end_to_end.py checks the whole path with two API processes, a demo service and the log worker running separately. For every fault it follows one change through its trace, the logs of both services, the workspace log list and the Prometheus counts, and checks that no fault name, workspace id or credential was collected. The log worker sends logs but no traces or metrics.

## Prometheus and Grafana
Both run only with `start-infra.ps1 -Monitoring`, because Grafana alone uses about 300 MB. Prometheus reads the Collector every 10 seconds and keeps up to 7 days or 512 MB. Grafana shows one dashboard from infrastructure/grafana. It is read-only without sign-in, has no admin account and must stay on loopback. These metrics cover whole services, not workspaces, so they are for operators of the platform and are not part of the tenant dashboard.

infrastructure/prometheus/alerts.yml covers high latency (p95 above 500 ms), server errors above 5% and a missing Collector. Alerts are visible in Prometheus and Grafana but notify nobody and do not open incidents; live alerts are task 27. Rates need steady traffic: a single simulation change is too little to raise a latency alert. If one service stops while others run, no alert fires.

## Logging
services/logs.py formats process logs as JSON and replaces the Uvicorn access log, which would include raw paths. Requests are logged by route template. Storage errors log the exception type only, because driver messages can contain connection details. Unexpected errors include a traceback. Each line carries the active trace id, which task 9 can use to join logs with traces.

## Log ingestion
Demo services queue workspace logs in memory and post them in batches to POST /ingest/logs. A failed batch is retried, and entry ids let the API skip repeats. A full queue drops new entries and counts them; entries still queued when a process is killed are lost.

Ingestion needs a shared bearer token (SENTINEL_INGEST_TOKEN, at least 32 characters) and is closed without one. The token trusts the sender to name the workspace, so it is only for our own services; customer integrations need a key per workspace. The route is outside /api, so the dashboard proxy does not expose it. Requests over 1 MB are refused, and logs for unknown workspaces are skipped.

GET /api/logs returns the signed-in workspace's logs, newest first, with service, level, trace and text filters and a cursor. All roles can read.

The blueprint keeps raw logs out of PostgreSQL. Until OpenSearch is connected, LogStore keeps only the latest 5000 entries per workspace in the main database. OpenSearch should replace that class without changing the routes.

Demo logs describe symptoms and never name the injected fault, so models cannot learn the answer from them. API logs carry no workspace and are not ingested.

## Log parsing
services/log_parser.py groups messages into patterns when they are stored, on the direct and the Kafka path. It follows the idea of the Drain algorithm: numbers, addresses, ids, times and quoted text are masked, then messages from the same service and level with the same number of words share a pattern when at least 70% of the words agree. Words that differ become `<*>`. Short messages must match exactly, so "job started" and "job failed" stay apart.

Patterns live in log_patterns per workspace and never mix between workspaces. A lock per workspace keeps parallel writers from adding the same pattern twice. Each workspace keeps the 500 patterns seen most recently. A count covers every log stored, including logs that retention has since removed; replaying removed logs counts them again. Logs stored before this feature have no pattern.

GET /api/log-patterns lists the most frequent patterns, and GET /api/logs accepts a pattern id. All roles can read both.

The parser is hand-written rather than a library, because it has to keep its state in the database for several processes. Its measured accuracy on five public datasets is in ai/README.md; it is weakest on OpenStack.

## Log streaming
With SENTINEL_KAFKA_SERVERS set, POST /ingest/logs checks each batch and publishes it to the Kafka topic sentinel.logs instead of writing to storage. It answers only after Kafka confirms every entry; otherwise it returns 503 and the sender retries. The workspace is the message key, so each workspace's logs stay in order.

services/log_worker.py is a separate process that stores the logs. It commits its position after storage, so a crash or database outage repeats messages instead of losing them, and entry ids remove the repeats. Messages are checked again with the same LogEntry model, because other producers may write to the topic. Invalid ones go unchanged to sentinel.logs.invalid with a reason that contains no values.

`--replay-since` stores everything Kafka still holds from a given time and leaves the worker's position alone. It covers all workspaces. Kafka keeps logs for 24 hours or 64 MB per partition, and invalid messages for 7 days.

Kafka is optional. Without it, ingestion writes straight to storage as before. The single local broker has no replicas or authentication and must stay on loopback. If the worker is stopped, logs wait in Kafka and are missing from the dashboard; nothing alerts on that yet.

## Build progress page
apps/web/app/progress reads TASKS.md, Git, trace files and health endpoints on the server. It needs no sign-in because it runs only under next dev on loopback; both the page and its data route return 404 in production. Simulation changes there cover all local workspaces but carry no workspace id.

## Target architecture
Instrument demo services with OpenTelemetry. Route events through Kafka for validation and replay. Use Prometheus for metrics, OpenSearch for logs, Qdrant for embeddings, Redis for transient state and PostgreSQL for tenant-scoped identity, incidents, events, feedback and audit. Store versioned data and models separately. Add RBAC before shared access. Extract workers only when needed.
Train on chronological splits of LogHub HDFS, BGL, Thunderbird and labelled simulations. Compare Isolation Forest and autoencoders, NLP classification, XGBoost and LSTM forecasting. Track drift and experiments in MLflow. Evaluate hybrid runbook retrieval with citations.
LangGraph supervisor coordinates monitoring, investigation, root cause, knowledge, remediation and reporting. Require dry run, human approval, verification and rollback for sandbox actions. Add live logs, service map, incident timelines, copilot, model registry, analytics, integrations and administration.
Release gates include automated tests, security review, CI, Kubernetes, demo recording and measured results. Targets only: anomaly F1 0.90, classification F1 0.85, prediction PR-AUC 0.80, retrieval Recall@5 0.85, cause top-3 0.80, p95 below 300 ms, alerts under 10 s, critical coverage at least 80%.

## V1 scope from the project blueprint
These items were agreed in the original blueprint. Task numbers refer to TASKS.md.

### Pages
| Page | Purpose | Task |
|---|---|---|
| Landing | Product introduction | 36 |
| Login and signup | Authentication (built) | 5 |
| Overview | Service health (first version built) | 36 |
| Live monitoring | Real-time metrics | 37 |
| Log explorer | Search and filter logs | 37 |
| Service map | Service dependencies | 37 |
| Incident center | Incident lifecycle | 38 |
| Incident details | Timeline and investigation | 38 |
| AI copilot | Conversational troubleshooting | 40 |
| Root cause explorer | Evidence and probable causes | 38 |
| Predictive analytics | Failure risk and forecasts | 41 |
| Model registry | Versions and performance | 41 |
| Knowledge base | Documentation and runbooks | 40 |
| Automation center | Approved remediation | 38 |
| Reports | Incident reports | 41 |
| Integrations | External connections | 42 |
| Settings | Users, roles and preferences (members built) | 42 |

The design system uses shadcn/ui on Tailwind.

### AI and data
- Severity prediction and incident classification compare Random Forest with text embeddings (19).
- Statistical baseline alongside Isolation Forest (18).
- RAG adds reranking to hybrid retrieval and returns citations (31).
- Engineer feedback on resolved incidents feeds a retraining pipeline, with drift checks (28).
- DVC versions datasets and MLflow tracks models (17, 21). The public archives do not need DVC: ai/datasets.py pins each one to a Zenodo record and checksum. dvc.yaml builds the feature tables and dvc.lock records their versions. DVC lives in its own folder (.tools), because installing it next to the project would change shared packages. MLflow does the same and stores its records in .local-mlflow. A model is approved only if it beats every simple method and reaches the target on validation.
- Thunderbird (29.6 GiB) is left out for now because it is too large for the development laptop.
- The fault simulator covers CPU, memory, database latency, connection failures and application errors, and labels each incident with its true cause (13).

### Delivery
- The OpenTelemetry Collector receives traces, metrics and logs (8).
- AWS is the proposed cloud target. Spending needs approval first (50).
- Swagger API documentation, technical report, demo video and interview notes ship with the release (54 to 56).

## Decisions that differ from the blueprint
- Sessions use random tokens in HttpOnly cookies, with only a hash stored, instead of JWT. Logout and role changes take effect at once.
- The demo services share one parameterised module but run as separate processes, instead of three copies in separate folders.
- Folders such as ai/ml, ai/rag and infrastructure/kubernetes are created with their first working code, not as empty placeholders.

Sign up to create an isolated workspace. Admins can create viewers and operators. Only operators and admins can change simulations. Send X-Sentinel header value 1 for writes. Sessions expire after eight hours.
