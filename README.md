# AIOps Sentinel
Local incident monitoring sandbox for Windows, Python 3.11 and Node 22. The first milestone demonstrates threshold detection, deduplication and recovery. Latency is simulated in process, or measured from local demo services.

## Run locally
From the repository root, in PowerShell with registry access:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.in
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn apps.api.main:factory --factory --port 8765
```

In another terminal:

```powershell
cd apps/web
npm install
npm run build
npm start
```

Open http://127.0.0.1:3000 and select **Create a workspace**. Choose a fault and select **Simulate fault**. Verify one incident appears. Select **Restore service** and check its resolved status. API explorer at http://127.0.0.1:8765/docs. Keep both services on loopback. Use the admin panel to add viewers or operators.

**Monitoring** shows how fast each service works and how often it fails. Select **Start live checks** to give the demo services regular work. **Logs** searches everything the services reported, and **Service map** shows what they were seen to depend on. These pages need the demo services, because only those write logs.

### Demo services
By default latency is simulated. To measure it from three separate local processes, run `.\start-demo.ps1` in its own terminal, then start the API in another one with:

```powershell
$env:SENTINEL_DEMO_URLS = "Payments=http://127.0.0.1:8771,Authentication=http://127.0.0.1:8772,Users=http://127.0.0.1:8773"
.\.venv\Scripts\python -m uvicorn apps.api.main:factory --factory --port 8765
```

The dashboard then shows "Latency measured from demo services". See [demo](demo/README.md).

### Tests and code style
From the repository root:

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m ruff format .
```

Unit tests are in tests/unit and API tests in tests/integration. Set `SENTINEL_TEST_URL` to a disposable PostgreSQL database to run the storage tests there too. tests/e2e/browser_flow.py is run by hand against a disposable local app.

### Logs
The API and demo services write one JSON object per line to stderr, with method, route template, status, duration and trace id. Raw paths, usernames and workspace ids are left out, and successful health checks are not logged.

### Log ingestion
`start-demo.ps1` and `start-api.ps1` create and share a local token in `.local-ingest.token`, which Git ignores. Demo services then send their logs to the API, and the dashboard lists them under **Recent logs**. If the API is not on port 8765, set `SENTINEL_INGEST_URL` in the demo terminal first. Without the scripts, set the same `SENTINEL_INGEST_TOKEN` in both terminals.

Similar messages are grouped under **Log patterns**. Select a pattern to see only its logs.

### Live alerts
The dashboard shows an alert under **Live alerts** when a service logs a failure or slow work (500 ms or more, see `LATENCY_MS`). Each one names the likely cause and closes when the service works normally again. Rules decide. A model can add its opinion for comparison; ai/DRIFT.md explains how to publish, select and roll back its versions, and how the dashboard notices that the logs no longer look like the training data.

### Knowledge base
Add Markdown, text or PDF files on the dashboard, or start with the runbooks of this project, and ask them questions. Answers are quotes with their source. Without further setup, documents are searched by their words. Two model files make the search better:

- `python -m ai.embedder` adds search by meaning. It uses the sentence model all-MiniLM-L6-v2, which must already be in your Hugging Face folder.
- `python -m ai.reranker --download` adds better order and quoted answers. It downloads 92 MB.

Then restart the API.

### Investigations
Choose Investigation at an alert and start it. Agents read the logs around the alert and your documents, and show the likely root cause, what supports it, and advice with its source. For an open alert they can propose an action. It runs only after an operator chooses Approve and run; the service is then checked, and the change is undone if it did not help.

### Log streaming with Kafka
Run each in its own terminal, with Docker Desktop open:

```powershell
.\start-demo.ps1
.\start-api.ps1 -Streaming
.\start-worker.ps1
```

Logs then go through Kafka before they reach the dashboard. To store older logs again, run `.\start-worker.ps1 -ReplaySince 2026-12-24T00:00:00+05:30`.

### Prometheus and Grafana
`.\start-infra.ps1 -Monitoring` also starts Prometheus (http://127.0.0.1:9090) and Grafana (http://127.0.0.1:3001, no sign-in). The first start takes a minute or two. Start the demo services and API with `-Docker` to fill the dashboard. `docker compose --profile "*" stop` stops everything.

`test-docker.ps1` starts monitoring too, and its test metrics stay visible in Grafana for a while.

### Telemetry
`-Docker` configures this for you. Otherwise set one or both variables in the API and demo service terminals before starting them. Telemetry is off without them.

- `SENTINEL_TRACE_DIR=traces` writes one JSON line per span to `traces/<service>.jsonl`. Files are replaced on each start and ignored by Git.
- `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` sends traces, metrics and logs to an OpenTelemetry Collector over HTTP.

### Build progress page
With `npm run dev`, open `/progress` to see current work, running services, recent simulation changes, uncommitted files, commits and the roadmap. It refreshes every 3 seconds and does not exist in production builds. "Working on now" reads the optional, Git-ignored `.local-status.json`: `{"title": "...", "updated": "<ISO time>", "steps": [{"text": "...", "state": "done|active|pending"}]}`.

### Docker: PostgreSQL, Redis, Qdrant and OpenTelemetry Collector
Optional. With Docker Desktop running:

```powershell
.\start-infra.ps1
.\start-api.ps1 -Docker
.\test-docker.ps1
docker compose --profile "*" stop
```

The first script creates a Git-ignored `.env` with a random password and starts the containers. `-Docker` makes the API use them; this database is separate from the default one, so sign up again there. `test-docker.ps1` runs the tests in their own database. The last command keeps the data. The password only applies when the database is first created. Port numbers can be changed in `.env`; see `.env.example`.

Run `.\start-demo.ps1 -Docker` as well to send demo telemetry to the Collector. Traces and logs appear in `.local-telemetry/`, metrics at http://127.0.0.1:8889/metrics.

Without Docker, set SENTINEL_DATABASE_URL to a postgresql+psycopg URL for PostgreSQL. Otherwise the Python entry point uses SQLite. Set SENTINEL_DB or LATENCY_MS in the API process environment to override defaults.

See [architecture](docs/PLAN.md), [roadmap](TASKS.md) and [verification](PROGRESS.md).
