# Stores logs from Kafka in the PostgreSQL container. Press Ctrl+C to stop.
# -ReplaySince stores older logs again and exits, e.g. -ReplaySince 2026-12-24T00:00:00+05:30
param([string]$ReplaySince)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
. ./start-infra.ps1 -Streaming
# The model runs for observation only. ai/release.py publishes and selects versions.
if (!$env:SENTINEL_MODELS -and (Test-Path data/models/releases/active.json)) {
    $env:SENTINEL_MODELS = 'data/models/releases'
}
$options = if ($ReplaySince) { '--replay-since', $ReplaySince } else { @() }
python -m services.log_worker @options
