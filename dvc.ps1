# Runs DVC from its own folder, so its packages never change the ones the project uses.
# Examples: .\dvc.ps1 repro    .\dvc.ps1 status
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!(Test-Path .tools/dvc/Scripts/dvc.exe)) {
    python -m venv .tools/dvc
    .tools/dvc/Scripts/python -m pip install -q dvc==3.67.1
    if ($LASTEXITCODE) { throw 'DVC could not be installed' }
}
& .tools/dvc/Scripts/dvc.exe @args
exit $LASTEXITCODE
