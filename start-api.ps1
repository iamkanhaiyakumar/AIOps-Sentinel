# -Docker uses the PostgreSQL, Redis and Collector containers instead of the local database.
# -Streaming does the same and sends logs through Kafka; start-worker.ps1 then stores them.
param([int]$Port = 8765, [switch]$Docker, [switch]$Streaming)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
. ./ingest-token.ps1
if ($Docker -or $Streaming) { . ./start-infra.ps1 -Streaming:$Streaming }
if (!$env:SENTINEL_DATABASE_URL -and (Test-Path .local-postgres/app.pw)) {
    $password = (Get-Content -Raw .local-postgres/app.pw).Trim()
    $env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel_app:$password@127.0.0.1:55440/sentinel"
}
# The model runs for observation only. ai/release.py publishes and selects versions.
if (!$env:SENTINEL_MODELS -and (Test-Path data/models/releases/active.json)) {
    $env:SENTINEL_MODELS = 'data/models/releases'
}
# Search in documents. ai/embedder.py makes the model; without it documents can only be read.
if (!$env:SENTINEL_EMBEDDER -and (Test-Path data/models/embedder/model.onnx)) {
    $env:SENTINEL_EMBEDDER = 'data/models/embedder'
}
# Puts search results in their final order. ai/reranker.py fetches it.
if (!$env:SENTINEL_RERANKER -and (Test-Path data/models/reranker/model.onnx)) {
    $env:SENTINEL_RERANKER = 'data/models/reranker'
}
# Without the Qdrant container, the index lives in a folder that one API process can use.
if (!$env:SENTINEL_QDRANT_URL -and !$env:SENTINEL_QDRANT_PATH) { $env:SENTINEL_QDRANT_PATH = '.local-qdrant' }
python -m uvicorn apps.api.main:factory --factory --host 127.0.0.1 --port $Port
