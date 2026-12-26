# Runs the test suite against the containers, in a separate test database.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$names = 'SENTINEL_DATABASE_URL', 'SENTINEL_REDIS_URL', 'SENTINEL_TEST_URL', 'SENTINEL_TEST_REDIS_URL',
    'OTEL_EXPORTER_OTLP_ENDPOINT', 'SENTINEL_COLLECTOR_METRICS_URL', 'SENTINEL_TEST_OTLP_URL',
    'SENTINEL_PROMETHEUS_URL', 'SENTINEL_GRAFANA_URL', 'SENTINEL_KAFKA_SERVERS', 'SENTINEL_TEST_KAFKA',
    'SENTINEL_QDRANT_URL', 'SENTINEL_QDRANT_KEY', 'SENTINEL_TEST_QDRANT'
$before = @{}
$names | ForEach-Object { $before[$_] = [Environment]::GetEnvironmentVariable($_) }
try {
    . ./start-infra.ps1 -Monitoring -Streaming
    $found = docker compose exec -T postgres psql -U sentinel -d sentinel -tAc "SELECT 1 FROM pg_database WHERE datname='sentinel_test'"
    if ($LASTEXITCODE) { throw 'PostgreSQL is not reachable' }
    if ($found -ne '1') {
        docker compose exec -T postgres createdb -U sentinel sentinel_test
        if ($LASTEXITCODE) { throw 'Could not create the test database' }
    }
    $env:SENTINEL_TEST_URL = $env:SENTINEL_DATABASE_URL -replace '/sentinel$', '/sentinel_test'
    $env:SENTINEL_TEST_REDIS_URL = $env:SENTINEL_REDIS_URL -replace '/0$', '/1'
    $env:SENTINEL_TEST_OTLP_URL = $env:OTEL_EXPORTER_OTLP_ENDPOINT
    $env:SENTINEL_TEST_KAFKA = $env:SENTINEL_KAFKA_SERVERS
    $env:SENTINEL_TEST_QDRANT = $env:SENTINEL_QDRANT_URL
    # Only the stream tests use Kafka; they set their own topics.
    $env:SENTINEL_KAFKA_SERVERS = $null
    python -m pytest -q @args
    $code = $LASTEXITCODE
} finally {
    $names | ForEach-Object { [Environment]::SetEnvironmentVariable($_, $before[$_]) }
}
exit $code
