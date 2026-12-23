# AIOps Sentinel • V1 plan

The 24–31 December 2026 sprint targets a tested observability and incident investigation product. Each day maps to seven items in TASKS.md. Keep local development free. Release and cloud spending require a separate decision.

## Current contract
Next.js proxies requests to FastAPI. GET /api/overview returns threshold in milliseconds, services and up to 50 incidents (active first). PUT /api/simulation/{service} accepts {"fault":true} or {"fault":false}. Supported names are Payments, Authentication and Users. Unknown services return 404 and invalid values return 422. Unix timestamps use seconds. GET /health/live checks the process and /health/ready reads storage.
PostgreSQL or SQLite and a partial unique index keep a single open incident per service across restarts. Demo samples are fixed. No external system is touched.

## Target architecture
Instrument demo services with OpenTelemetry. Route events through Kafka for validation and replay. Use Prometheus for metrics, OpenSearch for logs, Qdrant for embeddings, Redis for transient state and PostgreSQL for tenant-scoped identity, incidents, events, feedback and audit. Store versioned data and models separately. Add RBAC before shared access. Extract workers only when needed.
Train on chronological splits of LogHub HDFS, BGL, Thunderbird and labelled simulations. Compare Isolation Forest and autoencoders, NLP classification, XGBoost and LSTM forecasting. Track drift and experiments in MLflow. Evaluate hybrid runbook retrieval with citations.
LangGraph supervisor coordinates monitoring, investigation, root cause, knowledge, remediation and reporting. Require dry run, human approval, verification and rollback for sandbox actions. Add live logs, service map, incident timelines, copilot, model registry, analytics, integrations and administration.
Release gates include automated tests, security review, CI, Kubernetes, demo recording and measured results. Targets only: anomaly F1 0.90, classification F1 0.85, prediction PR-AUC 0.80, retrieval Recall@5 0.85, cause top-3 0.80, p95 below 300 ms, alerts under 10 s, critical coverage at least 80%.

Sign up to create an isolated workspace. Admins can create viewers and operators. Only operators and admins can change simulations. Send X-Sentinel header value 1 for writes. Sessions expire after eight hours.
