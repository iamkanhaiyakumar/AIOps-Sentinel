# Starts PostgreSQL and Redis in Docker and waits until both are healthy.
# Dot-source it to also set the connection variables in the current terminal.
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
$config = @{ POSTGRES_PORT = '5433'; REDIS_PORT = '6379' }
Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([A-Z_]+)\s*=\s*(.*?)\s*$' -and $Matches[2]) { $config[$Matches[1]] = $Matches[2] }
}
if (!$config.POSTGRES_PASSWORD) { throw 'Set POSTGRES_PASSWORD in .env' }
docker compose --project-directory $PSScriptRoot up -d --wait
if ($LASTEXITCODE) { throw 'Containers did not start. Is Docker Desktop running?' }
$secret = [Uri]::EscapeDataString($config.POSTGRES_PASSWORD)
$env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel:$secret@127.0.0.1:$($config.POSTGRES_PORT)/sentinel"
$env:SENTINEL_REDIS_URL = "redis://127.0.0.1:$($config.REDIS_PORT)/0"
