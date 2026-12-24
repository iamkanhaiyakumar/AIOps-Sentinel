# Starts PostgreSQL, Redis, Qdrant and the OpenTelemetry Collector in Docker and waits until they are healthy.
# Dot-source it to also set the connection variables in the current terminal.
# -Monitoring also starts Prometheus and Grafana, which need more memory.
# -Streaming also starts Kafka, and the API then sends logs through it.
param([switch]$Monitoring, [switch]$Streaming)
$ErrorActionPreference = 'Stop'
$envFile = Join-Path $PSScriptRoot '.env'
if (!(Test-Path $envFile)) {
    $bytes = New-Object byte[] 24
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $random.GetBytes($bytes)
    $random.Dispose()
    $value = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    [IO.File]::WriteAllText($envFile, "POSTGRES_PASSWORD=$value`nPOSTGRES_PORT=5433`nREDIS_PORT=6379`n")
}
# Older .env files have no key for Qdrant yet. Everything already in the file stays.
if (!(Select-String -Quiet -Path $envFile -Pattern '^\s*QDRANT_API_KEY\s*=\s*\S')) {
    $bytes = New-Object byte[] 24
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $random.GetBytes($bytes)
    $random.Dispose()
    $value = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    [IO.File]::AppendAllText($envFile, "`nQDRANT_API_KEY=$value`n")
}
$config = @{
    POSTGRES_PORT = '5433'; REDIS_PORT = '6379'
    OTLP_PORT = '4318'; COLLECTOR_METRICS_PORT = '8889'; COLLECTOR_HEALTH_PORT = '13133'
    PROMETHEUS_PORT = '9090'; GRAFANA_PORT = '3001'; KAFKA_PORT = '9092'
    QDRANT_PORT = '6333'
}
Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([A-Z_]+)\s*=\s*(.*?)\s*$' -and $Matches[2]) { $config[$Matches[1]] = $Matches[2] }
}
if (!$config.POSTGRES_PASSWORD) { throw 'Set POSTGRES_PASSWORD in .env' }
# Created here so Docker does not create it with other permissions.
New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot '.local-telemetry') | Out-Null
$extra = @()
if ($Monitoring) { $extra += '--profile', 'monitoring' }
if ($Streaming) { $extra += '--profile', 'streaming' }
docker compose --project-directory $PSScriptRoot @extra up -d --wait
if ($LASTEXITCODE) { throw 'Containers did not start. Is Docker Desktop running?' }
$healthy = $false
for ($try = 0; !$healthy -and $try -lt 30; $try++) {
    try {
        Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:$($config.COLLECTOR_HEALTH_PORT)/" | Out-Null
        $healthy = $true
    } catch { Start-Sleep -Seconds 1 }
}
if (!$healthy) { throw 'The Collector did not start. Run: docker compose logs collector' }
$secret = [Uri]::EscapeDataString($config.POSTGRES_PASSWORD)
$env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel:$secret@127.0.0.1:$($config.POSTGRES_PORT)/sentinel"
$env:SENTINEL_REDIS_URL = "redis://127.0.0.1:$($config.REDIS_PORT)/0"
$env:OTEL_EXPORTER_OTLP_ENDPOINT = "http://127.0.0.1:$($config.OTLP_PORT)"
$env:SENTINEL_QDRANT_URL = "http://127.0.0.1:$($config.QDRANT_PORT)"
$env:SENTINEL_QDRANT_KEY = $config.QDRANT_API_KEY
if ($Streaming) { $env:SENTINEL_KAFKA_SERVERS = "127.0.0.1:$($config.KAFKA_PORT)" }
if ($Monitoring) {
    $env:SENTINEL_PROMETHEUS_URL = "http://127.0.0.1:$($config.PROMETHEUS_PORT)"
    $env:SENTINEL_GRAFANA_URL = "http://127.0.0.1:$($config.GRAFANA_PORT)"
    Write-Host "Grafana: $env:SENTINEL_GRAFANA_URL  Prometheus: $env:SENTINEL_PROMETHEUS_URL"
}
$env:SENTINEL_COLLECTOR_METRICS_URL = "http://127.0.0.1:$($config.COLLECTOR_METRICS_PORT)/metrics"
