# Runs the three demo services on loopback. Press Ctrl+C to stop them.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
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
