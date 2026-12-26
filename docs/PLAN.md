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

infrastructure/prometheus/alerts.yml covers high latency (p95 above 500 ms), server errors above 5% and a missing Collector. Alerts are visible in Prometheus and Grafana but notify nobody and do not open incidents; live alerts come from the logs, see Live alerts. Rates need steady traffic: a single simulation change is too little to raise a latency alert. If one service stops while others run, no alert fires.

## Logging
services/logs.py formats process logs as JSON and replaces the Uvicorn access log, which would include raw paths. Requests are logged by route template. Storage errors log the exception type only, because driver messages can contain connection details. Unexpected errors include a traceback. Each line carries the active trace id, which task 9 can use to join logs with traces.

## Log ingestion
Demo services queue workspace logs in memory and post them in batches to POST /ingest/logs. A failed batch is retried, and entry ids let the API skip repeats. A full queue drops new entries and counts them; entries still queued when a process is killed are lost.

Ingestion needs a shared bearer token (SENTINEL_INGEST_TOKEN, at least 32 characters) and is closed without one. The token trusts the sender to name the workspace, so it is only for our own services; customer integrations need a key per workspace. The route is outside /api, so the dashboard proxy does not expose it. Requests over 1 MB are refused, and logs for unknown workspaces are skipped.

GET /api/logs returns the signed-in workspace's logs, newest first, with service, level, trace and text filters and a cursor. All roles can read.

The blueprint keeps raw logs out of PostgreSQL. Until OpenSearch is connected, LogStore keeps only the latest 5000 entries per workspace in the main database. OpenSearch should replace that class without changing the routes.

Demo logs describe symptoms and never name the injected fault, so models cannot learn the answer from them. API logs carry no workspace and are not ingested.

## Monitoring, log explorer and service map
services/metrics.py calculates numbers per service from the logs of one workspace: work done, slow and failed, the median and the 95th percentile of the duration. Prometheus is not used for this, because it measures the processes for all workspaces together. A log without a numeric duration_ms is not counted as work. A period has 30 steps that begin at round times. If retention has already removed logs of the period, the answer says that it is not complete.

- GET /api/metrics and GET /api/service-map take 5 to 1440 minutes. GET /api/logs/histogram counts logs per level with the filters of the log search. All roles can read them.
- POST /api/checks/{service} lets a service do one piece of work with its current setting, so that there is something to measure. It needs an operator. The page repeats it every 5 seconds while live checks are on, and stops when it is closed or in the background. Each check is a normal log: it can open or close alerts, counts towards retention, and is seen by the drift check.
- The service map shows only what logs prove: database time, refused connections and requests that several services worked on. It cannot name the dependency that refused, and does not know whether services share a database. The demo services do not call each other, so the last kind does not appear with them.
- The address of the log explorer holds its filters. Reading older logs pauses the list, because new logs would move it.
- The pages ask every 3 to 5 seconds. Task 39 replaces that with WebSockets.

## Log parsing
services/log_parser.py groups messages into patterns when they are stored, on the direct and the Kafka path. It follows the idea of the Drain algorithm: numbers, addresses, ids, times and quoted text are masked, then messages from the same service and level with the same number of words share a pattern when at least 70% of the words agree. Words that differ become `<*>`. Short messages must match exactly, so "job started" and "job failed" stay apart.

Patterns live in log_patterns per workspace and never mix between workspaces. A lock per workspace keeps parallel writers from adding the same pattern twice. Each workspace keeps the 500 patterns seen most recently. A count covers every log stored, including logs that retention has since removed; replaying removed logs counts them again. Logs stored before this feature have no pattern.

GET /api/log-patterns lists the most frequent patterns, and GET /api/logs accepts a pattern id. All roles can read both.

The parser is hand-written rather than a library, because it has to keep its state in the database for several processes. Its measured accuracy on five public datasets is in ai/README.md; it is weakest on OpenStack.

## Inference
services/inference.py judges a log: is it a problem, and what is the likely cause? Rules decide, because no trained model was approved (ai/MODELS.md). A log at level error or critical is a problem, and so is work that takes LATENCY_MS or longer. The cause comes from the hand-written rule in ai/classify.py, which now calls this code, so the evaluated rule and the running one cannot drift apart. Without all four measurements slow work gets no cause.

A model can run beside the rules for observation. Its answer is stored and shown apart from the decision and never changes it. Below 60% of the votes it answers "unknown". ai/export.py writes the incident-cause Random Forest as JSON and compares it with the original on known and unseen inputs. The application then needs no scikit-learn, and no pickle, which could run code when loaded. A missing or damaged model is logged and the rules go on alone. The observed model learned from the same simulator, so its agreement says nothing about real incidents.

Routes, for all roles: GET /api/inference lists the methods in use, POST /api/inference judges one log without storing it, and GET /api/incidents/{id}/analysis explains an incident from the logs of its workspace, with the log used as evidence. A healthy log separates one problem from the next. If retention has removed the logs, the answer is that no logs show the problem. The injected fault is never read or returned; only administrators see it, at GET /api/incident-causes.

The BGL and HDFS detectors are not connected. They know the messages of those systems, not ours. The next-hour forecast is not offered, because it scored 0.19.

## Model versions and drift
services/releases.py keeps every published model with its manifest and remembers which one is selected. SENTINEL_MODELS names the folder; the start scripts set it once a version is selected. The name of a version is the checksum of its content. Selecting and rolling back is done on the command line (`python -m ai.release`), because one model serves all workspaces and an administrator of one workspace must not change it for the others. Processes read the selection when they start, so all logs of a process are judged by one version.

services/drift.py compares recent logs with the training data stored in the manifest. GET /api/models lists the versions and GET /api/models/drift answers for the signed-in workspace; all roles can read both. The report is calculated on request and not stored. ai/DRIFT.md has the checks, their measured reliability and their limits.

## Live alerts
services/alerts.py judges every new log inside the transaction that stores it, in the API or in the Kafka worker. A log and its alert are saved together or not at all, and a repeated log is not judged twice. Judging inside the transaction makes storage slightly slower but needs no second consumer.

A service has at most one open alert for each symptom (failures or slow work) in a workspace; further logs raise its count. A later healthy log closes it. Healthy means measured work at level info or debug under the limit; other logs prove nothing, so an alert can stay open if a service goes silent. A batch is judged in the order of its times, so two problems with a recovery between them give two alerts. If logs of different batches arrive out of order, a late problem still closes when its recovery is already stored, but two problems whose recovery arrives after both stay one alert. Logs older than 15 minutes, for example from a Kafka replay, and logs more than a minute in the future raise nothing.

GET /api/alerts is open to all roles. Administrators and operators can acknowledge an alert or close it by hand; the next problem then opens a new one. Each workspace keeps its latest 500 alerts and every open one. Alerts are separate from incidents, which come from the simulation's own measurement. Alerts notify nobody outside the dashboard yet, and a silent service or a stopped worker raises none.

## Documents
Each workspace has its own documents: Markdown, UTF-8 text or PDF, up to 1 MB, 500,000 characters and 200 pages, and at most 200 documents. services/document_text.py reads a file and cuts it into passages of up to 900 characters at headings, paragraphs or sentences. A passage keeps its headings and, for a PDF, its page, so that answers can name their source. PDF files are only read for text; scanned pages without text are refused, and so are files with a password.

The file name is the title. Uploading the same title replaces the document and raises its version; the same content changes nothing. The original file and older versions are not kept. All roles can read and search, administrators and operators can add, and only administrators can delete. knowledge/runbooks holds eight runbooks for the sandbox, which a workspace can add with one button.

## Search and answers
A question is searched in two ways. services/keywords.py ranks passages by shared words (BM25) from a word list in the database. Search by meaning uses vectors, described below. Both lists are joined, and a second model, the reranker, reads the best 12 passages and puts them in order. The answer quotes up to three sentences word for word, each with its document, version, heading and page. No language model writes text. If no passage fits well enough, the answer says so and shows only the nearest passages.

Every part can fail alone: without Qdrant the words are still searched, and without the reranker the joined order is shown, but no answer. The response names the methods that were used.

services/embeddings.py turns every passage into a vector and Qdrant finds the nearest ones. The database stays the original and Qdrant is a copy that can be rebuilt. It stores vectors, ids and the workspace id, but no text. Every search is limited to the workspace inside Qdrant, and every hit is read from the database again with the workspace id. A deleted document is therefore gone at once, even if Qdrant is down.

A background thread in the API brings the index up to date after each change and every 30 seconds. An outage of Qdrant only delays this; uploads and the search by words still work. A lost collection is built again. Each version of the embedding model has its own collection, because vectors of different models cannot be compared; old collections are not deleted.

With `start-infra.ps1`, Qdrant runs in a container with a random key from .env, on loopback only and without usage reports. Otherwise the API uses Qdrant's local mode in the folder .local-qdrant. That folder serves one process and is meant for development. Without the model file, documents are searched by their words only. ai/RETRIEVAL.md has the measured quality.

Questions are sent in the request body, because they can be private and addresses end up in logs.

## Agents
An operator can start an investigation of an alert. A supervisor (services/supervisor.py) puts four agents to work, built as graphs with LangGraph:

- The investigation agent reads the logs. After each check it decides from its findings what to check next: which logs show the problem, then the logged errors or where the time went, then the request's other logs, then problems of other services. It reports facts with examples and names no root cause of its own.
- The root cause agent weighs the findings. It names the most likely cause and the service where it probably began, with what supports and what contradicts it. Confidence is high if at least 60% of the logs agree and nothing contradicts, medium if something does, and low without that majority. If the measurements are so close to a limit that slightly different ones would give another cause, that counts as a contradiction. If equally many logs point to two causes, it names both with low confidence. These are rules, not probabilities; ai/INVESTIGATIONS.md measures how often they are right.
- The knowledge agent asks the documents what to check and how to fix the likely cause. If nothing fits, it asks once more in other words, and otherwise says that it found nothing. Every piece of advice is a quote with its source.
- The remediation agent may propose one of the predefined actions, but only for an open alert with high or medium confidence.

After each agent the supervisor decides who comes next. If one agent fails, the others still report, and the report says so. Without the database there is no report.

The decisions are rules, not a language model. That costs nothing, keeps logs and documents on the server and makes every report repeatable; the price is that the agents only know the checks written for them. A language model could later take over single decisions without changing the graphs.

The agents can read and propose, never act. Logs can contain text from strangers, so their text is shown but never decides a step. Only the name of an exception, if it is a plain name, becomes part of a question. LangGraph's own tracing service is switched off. Reports are stored per workspace, one for each alert, and deleted with it. All roles can read them. One investigation runs at a time per workspace.

## Approved remediation
services/remediation.py holds the only actions that exist. Today that is one: restore a sandbox service by ending its simulated fault. Nothing in a log, a document or a request can add another.

1. **Dry run.** The proposal lists what would happen. It checks that a fault is set and changes nothing.
2. **Approval.** An operator or administrator approves or rejects it. A proposal is valid for 15 minutes and is replaced by a newer one for the same service. Each can be decided once, also with several API processes.
3. **Action and check.** The action runs under the lock of the service and is skipped if the alert or the fault is over by then. The service has to work normally twice in a row.
4. **Rollback.** Otherwise the previous setting comes back.

The latest 500 proposals of a workspace stay on record with who decided, when, and the result. The person who started the investigation may also approve, because a workspace can have a single member; the proposal always comes from the agent, the decision always from a person. If the process dies during an action, the record says after two minutes that the outcome is unknown.

The control of the sandbox has to read the injected fault to be able to restore it (services/sandbox.py). That is the hidden answer for the models, so it is never stored with the proposal, logged or shown.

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

The design system follows shadcn/ui on Tailwind: the components are files of this project (apps/web/components/ui), not a library that hides them.
- Colours are tokens in apps/web/app/style.css, once for the dark and once for the light theme. Screens never use fixed colours. A test calculates the contrast of the pairs in use: 4.5 to 1 for text, 3 to 1 for the edges of controls.
- A state is always a word with a shape and a colour, so nobody has to tell colours apart.
- Select fields are those of the browser, because they already work with keyboards, phones and screen readers. Only four small packages were added.
- Dark is the default. The choice of the light theme is stored in the browser and applied before the first paint.
- /design shows all components while developing. Like /progress, it does not exist in the production build.
- / introduces the product, /overview is the dashboard. Monitoring, logs and the service map have their own pages; its other sections follow in tasks 38 to 42.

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
