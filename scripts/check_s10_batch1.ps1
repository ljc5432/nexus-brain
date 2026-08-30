$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    throw ".venv does not exist. Run scripts\bootstrap.cmd first."
}

function Invoke-Step {
    param([string]$Name, [scriptblock]$Command)
    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

Invoke-Step "S10 Batch1 evaluation foundation" {
    & $Python -m pytest `
        tests/unit/test_evaluation_datasets.py `
        tests/unit/test_evaluation_metrics.py `
        tests/unit/test_evaluation_runner.py `
        tests/unit/test_storage.py `
        -vv
}

Invoke-Step "Full Nexus regression" {
    & (Join-Path $Root "scripts\check.ps1")
}

Write-Host ""
Write-Host "S10 BATCH1 AUTOMATED CHECKS PASS" -ForegroundColor Green
