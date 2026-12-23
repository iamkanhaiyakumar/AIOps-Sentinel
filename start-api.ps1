# -Docker uses the PostgreSQL, Redis and Collector containers instead of the local database.
param([int]$Port = 8765, [switch]$Docker)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
. ./ingest-token.ps1
if ($Docker) { . ./start-infra.ps1 }
if (!$env:SENTINEL_DATABASE_URL -and (Test-Path .local-postgres/app.pw)) {
    $password = (Get-Content -Raw .local-postgres/app.pw).Trim()
    $env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel_app:$password@127.0.0.1:55440/sentinel"
}
python -m uvicorn apps.api.main:factory --factory --host 127.0.0.1 --port $Port
