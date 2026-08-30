param(
    [string]$ReadRunId = "",
    [string]$WriteRunId = "",
    [string]$RejectRunId = "",
    [string]$EditRunId = "",
    [string]$ResumeRunId = "",
    [string]$CancelRunId = "",
    [string]$McpRunId = ""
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

Invoke-Step "G9 deterministic Action regression" {
    & $Python -m pytest `
        tests/unit/test_action_contracts.py `
        tests/unit/test_action_policy.py `
        tests/unit/test_action_builtin_tools.py `
        tests/unit/test_action_runtime_core.py `
        tests/unit/test_action_planning.py `
        tests/unit/test_action_reliability.py `
        tests/integration/test_action_worker.py `
        tests/integration/test_action_api.py `
        tests/integration/test_action_diagnostics.py `
        tests/integration/test_action_mcp_worker.py `
        tests/security/test_action_mcp_policy.py `
        tests/security/test_action_sandbox.py `
        -vv
}

Invoke-Step "Full Nexus regression" {
    & (Join-Path $Root "scripts\check.ps1")
}

$Cases = @(
    @{ Id = "01_read_auto"; Run = $ReadRunId },
    @{ Id = "02_write_approve"; Run = $WriteRunId },
    @{ Id = "03_reject_replan"; Run = $RejectRunId },
    @{ Id = "04_edit_approve"; Run = $EditRunId },
    @{ Id = "05_resume_idempotency"; Run = $ResumeRunId },
    @{ Id = "06_cancel_strict"; Run = $CancelRunId },
    @{ Id = "07_mcp_approval"; Run = $McpRunId }
)

foreach ($Case in $Cases) {
    if (-not [string]::IsNullOrWhiteSpace($Case.Run)) {
        Invoke-Step "G9 persisted case $($Case.Id)" {
            & $Python scripts/eval_action_g9.py `
                --run-id $Case.Run `
                --case-id $Case.Id
        }
    }
}

Write-Host ""
Write-Host "G9 AUTOMATED ACCEPTANCE PASS" -ForegroundColor Green
Write-Host "Desktop manual checks in docs/S9_G9_ACCEPTANCE.md remain required before closing S9."
