$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw ".venv does not exist." }
Set-Location $Root
& $Python scripts\check_s11_product_packaging.py
if ($LASTEXITCODE -ne 0) { throw "S11 product packaging contract failed" }
Write-Host "S11 PRODUCT PACKAGING PASS" -ForegroundColor Green
