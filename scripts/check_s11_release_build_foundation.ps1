$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

Write-Host "==> S11 release identity" -ForegroundColor Cyan
.\scripts\check_s11_release_identity.ps1

Write-Host "==> S11 release dependency lock" -ForegroundColor Cyan
.\scripts\check_s11_release_dependencies.ps1

Write-Host "==> S11 source archive from staged Git index" -ForegroundColor Cyan
.\scripts\check_s11_source_archive.ps1 -FromIndex

Write-Host "==> Build packaged Python runtime" -ForegroundColor Cyan
.\scripts\build_s11_python_runtime.ps1

Write-Host "==> Verify packaged Python runtime" -ForegroundColor Cyan
.\scripts\verify_s11_python_runtime.ps1

Write-Host ""
Write-Host "S11 RELEASE BUILD FOUNDATION PASS" -ForegroundColor Green
