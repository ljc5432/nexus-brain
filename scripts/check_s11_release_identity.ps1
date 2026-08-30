$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    throw ".venv does not exist. Run scripts\bootstrap.cmd first."
}

Write-Host "==> S11 release identity" -ForegroundColor Cyan
& $Python scripts\sync_release_identity.py --check
if ($LASTEXITCODE -ne 0) {
    throw "S11 release identity check failed with exit code $LASTEXITCODE"
}

Write-Host "S11 RELEASE IDENTITY PASS" -ForegroundColor Green
