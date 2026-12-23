# Shares one local ingestion token between start-api.ps1 and start-demo.ps1. Git ignores the file.
if (!$env:SENTINEL_INGEST_TOKEN) {
    $file = Join-Path $PSScriptRoot '.local-ingest.token'
    if (!(Test-Path $file)) {
        $bytes = New-Object byte[] 32
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        $random.GetBytes($bytes)
        $random.Dispose()
        $value = -join ($bytes | ForEach-Object { $_.ToString('x2') })
        # Fails if the other script has just created the file, which is then used instead.
        try { New-Item -ItemType File -Path $file -Value $value -ErrorAction Stop | Out-Null } catch { Start-Sleep -Milliseconds 200 }
    }
    $env:SENTINEL_INGEST_TOKEN = (Get-Content -Raw $file).Trim()
}
