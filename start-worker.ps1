# Stores logs from Kafka in the PostgreSQL container. Press Ctrl+C to stop.
# -ReplaySince stores older logs again and exits, e.g. -ReplaySince 2026-12-24T00:00:00+05:30
param([string]$ReplaySince)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
. ./start-infra.ps1 -Streaming
$options = if ($ReplaySince) { '--replay-since', $ReplaySince } else { @() }
python -m services.log_worker @options
