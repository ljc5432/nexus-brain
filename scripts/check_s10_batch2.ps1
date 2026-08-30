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

Invoke-Step "S10 Batch2 semantic evaluation" {
    & $Python -m pytest `
        tests/unit/test_evaluation_semantic_judge.py `
        tests/unit/test_evaluation_telemetry.py `
        tests/unit/test_evaluation_cjk.py `
        -vv
}

Invoke-Step "S10 Batch2 reliability fault injection" {
    & $Python -m pytest `
        tests/unit/test_evaluation_faults.py `
        tests/integration/test_s10_fault_injection.py `
        tests/unit/test_structured_model_output.py `
        tests/integration/test_research_planning_worker.py `
        tests/integration/test_action_worker.py `
        -vv
}

Invoke-Step "S10 Batch2 security regression" {
    & $Python -m pytest `
        tests/security/test_s10_security_regression.py `
        tests/unit/test_action_policy.py `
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
        -vv
}

Invoke-Step "Full Nexus regression" {
    & (Join-Path $Root "scripts\check.ps1")
}

Write-Host ""
Write-Host "S10 BATCH2 AUTOMATED CHECKS PASS" -ForegroundColor Green
