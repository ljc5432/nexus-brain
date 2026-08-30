$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) { throw ".venv does not exist." }

Write-Host "==> S11 release dependency lock" -ForegroundColor Cyan
& $Python scripts\check_s11_release_dependencies.py
if ($LASTEXITCODE -ne 0) { throw "S11 release dependency lock check failed" }
Write-Host "S11 RELEASE DEPENDENCY PASS" -ForegroundColor Green
