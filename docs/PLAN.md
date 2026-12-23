# AIOps Sentinel • V1 plan

The 24–31 December 2026 sprint targets a tested observability and incident investigation product. Each day maps to seven items in TASKS.md. Keep local development free. Release and cloud spending require a separate decision.

## Current contract
Next.js proxies requests to FastAPI. GET /api/overview returns threshold in milliseconds, services and up to 50 incidents (active first). PUT /api/simulation/{service} accepts {"fault":true} or {"fault":false}. Supported names are Payments, Authentication and Users. Unknown services return 404 and invalid values return 422. Unix timestamps use seconds. GET /health/live checks the process and /health/ready reads storage.
PostgreSQL or SQLite and a partial unique index keep a single open incident per service across restarts. Without demo services, samples are fixed. No external system is touched.

## Demo services
SENTINEL_DEMO_URLS switches the API from fixed samples to measured latency; GET /api/overview reports which one in source ("simulated" or "measured"). A simulation change sets the fault on the demo service, times one GET /work round trip and records it. Faults are scoped by an X-Workspace header so tenants stay isolated. Fault, probe and record run under a lock per tenant and service, because a slow faulty probe could otherwise reopen an incident after recovery. The lock is in process, so run one API worker. If a demo service fails, the API returns 502 and records nothing. Demo services have no authentication and must stay on loopback.

## Tracing
services/telemetry.py builds one tracer provider per process and passes it in explicitly, so tests stay isolated. FastAPI and HTTPX instrumentation carry the W3C traceparent header from the API to the demo services. A simulation.change span records the service, fault and latency. Usernames, workspace ids, cookies and request bodies are not recorded; member URLs contain an opaque account id. Health checks are excluded. Local trace files use a synchronous exporter and are for development only; OTLP export is batched.

## Build progress page
apps/web/app/progress reads TASKS.md, Git, trace files and health endpoints on the server. It needs no sign-in because it runs only under next dev on loopback; both the page and its data route return 404 in production. Simulation changes there cover all local workspaces but carry no workspace id.

## Target architecture
Instrument demo services with OpenTelemetry. Route events through Kafka for validation and replay. Use Prometheus for metrics, OpenSearch for logs, Qdrant for embeddings, Redis for transient state and PostgreSQL for tenant-scoped identity, incidents, events, feedback and audit. Store versioned data and models separately. Add RBAC before shared access. Extract workers only when needed.
Train on chronological splits of LogHub HDFS, BGL, Thunderbird and labelled simulations. Compare Isolation Forest and autoencoders, NLP classification, XGBoost and LSTM forecasting. Track drift and experiments in MLflow. Evaluate hybrid runbook retrieval with citations.
LangGraph supervisor coordinates monitoring, investigation, root cause, knowledge, remediation and reporting. Require dry run, human approval, verification and rollback for sandbox actions. Add live logs, service map, incident timelines, copilot, model registry, analytics, integrations and administration.
Release gates include automated tests, security review, CI, Kubernetes, demo recording and measured results. Targets only: anomaly F1 0.90, classification F1 0.85, prediction PR-AUC 0.80, retrieval Recall@5 0.85, cause top-3 0.80, p95 below 300 ms, alerts under 10 s, critical coverage at least 80%.

Sign up to create an isolated workspace. Admins can create viewers and operators. Only operators and admins can change simulations. Send X-Sentinel header value 1 for writes. Sessions expire after eight hours.
