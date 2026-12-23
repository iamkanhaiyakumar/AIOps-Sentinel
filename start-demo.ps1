# Runs the three demo services on loopback. Press Ctrl+C to stop them.
# -Docker sends their traces, metrics and logs to the Collector container.
param([switch]$Docker)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
. ./ingest-token.ps1
if ($Docker) { . ./start-infra.ps1 }
if (!$env:SENTINEL_INGEST_URL) { $env:SENTINEL_INGEST_URL = 'http://127.0.0.1:8765' }
$services = [ordered]@{ payments = 8771; authentication = 8772; users = 8773 }
$running = @()
try {
    foreach ($name in $services.Keys) {
        $running += Start-Process python -PassThru -NoNewWindow -ArgumentList @(
            '-m', 'uvicorn', "demo.service:$name", '--factory', '--host', '127.0.0.1', '--port', $services[$name])
    }
    Wait-Process -Id $running.Id
} finally {
    $running | Where-Object { !$_.HasExited } | Stop-Process
}
