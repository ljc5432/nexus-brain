param(
    [string]$RunId = ""
)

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

Invoke-Step "Final G10 evaluation product closure" {
    & $Python -m pytest `
        tests/unit/test_evaluation_release_adapters.py `
        tests/integration/test_evaluation_api.py `
        tests/integration/test_evaluation_feedback.py `
        -vv
}

Invoke-Step "S10 semantic, reliability and security regression" {
    & $Python -m pytest `
        tests/unit/test_evaluation_semantic_judge.py `
        tests/unit/test_evaluation_telemetry.py `
        tests/unit/test_evaluation_cjk.py `
        tests/unit/test_evaluation_faults.py `
        tests/integration/test_s10_fault_injection.py `
        tests/security/test_s10_security_regression.py `
        tests/security/test_action_mcp_policy.py `
        tests/security/test_action_sandbox.py `
        tests/security/test_research_provenance.py `
        -vv
}

Invoke-Step "S10 evaluation foundation regression" {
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

if ($RunId) {
    Invoke-Step "Persisted strict G10 release report" {
        & $Python .\scripts\eval_g10_report.py --run-id $RunId
    }
}

Write-Host ""
Write-Host "FINAL G10 AUTOMATED CHECKS PASS" -ForegroundColor Green
if (-not $RunId) {
    Write-Host "Run the real Desktop acceptance, then execute: .\scripts\check_g10.ps1 -RunId <G10_EVAL_RUN_ID>" -ForegroundColor Yellow
}
