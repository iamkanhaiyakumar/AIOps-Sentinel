# Runs MLflow from its own folder, so its packages never change the ones the project uses.
# .\mlflow.ps1 register   records the evaluated models
# .\mlflow.ps1 ui         shows them on http://127.0.0.1:5055 until Ctrl+C
# .\mlflow.ps1 test       runs the registry tests
param([Parameter(Mandatory)][ValidateSet('register', 'ui', 'test')][string]$Action)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.tools/mlflow/Scripts/python.exe'
if (!(Test-Path .tools/mlflow/Scripts/mlflow.exe)) {
    python -m venv --system-site-packages .tools/mlflow
    & $python -m pip install -q mlflow==3.19.0
    if ($LASTEXITCODE) { throw 'MLflow could not be installed' }
}
$env:MLFLOW_DISABLE_TELEMETRY = 'true'
$env:DO_NOT_TRACK = 'true'
$env:PYTHONUTF8 = '1'
switch ($Action) {
    'register' { & $python -m ai.registry }
    'test' { & $python -m pytest -q tests/unit/test_registry.py }
    'ui' {
        $store = "sqlite:///$($PWD.Path -replace '\\', '/')/.local-mlflow/mlflow.db"
        & $python -m mlflow ui --backend-store-uri $store --host 127.0.0.1 --port 5055 --workers 1
    }
}
exit $LASTEXITCODE
