$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Qdrant = Join-Path $Root "vendor\qdrant\1.19.0\qdrant.exe"

if (-not (Test-Path $Python)) { throw ".venv does not exist. Run scripts\bootstrap.cmd first." }
if (-not (Test-Path $Qdrant)) { throw "Qdrant runtime missing. Run scripts\bootstrap-runtime.ps1 first." }

function Invoke-Step {
    param([string]$Name, [scriptblock]$Command)
    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

Invoke-Step "Python environment" { & $Python -c "import sys; assert '.venv' in sys.executable; print(sys.executable)" }
Invoke-Step "pip dependency check" { & $Python -m pip check }
Invoke-Step "S11 release identity" { & $Python scripts/sync_release_identity.py --check }
Invoke-Step "S11 release dependency lock" { & $Python scripts/check_s11_release_dependencies.py }
Invoke-Step "S11 product packaging contract" { & $Python scripts/check_s11_product_packaging.py }
Invoke-Step "Ruff lint" { & $Python -m ruff check . }
Invoke-Step "Ruff format" { & $Python -m ruff format --check . }
Invoke-Step "mypy" { & $Python -m mypy }
Invoke-Step "pytest" { & $Python -m pytest }
Invoke-Step "repository hygiene" { & $Python scripts/repo_hygiene.py }
Invoke-Step "secret scan" { & $Python scripts/check_secrets.py }
Invoke-Step "web typecheck" { corepack pnpm --dir apps/web run typecheck }
Invoke-Step "web build" { corepack pnpm --dir apps/web run build }
# Tauri validates its resource path even for development checks. Packaging fills it later.
New-Item -ItemType Directory -Force (Join-Path $Root "build/s11/runtime") | Out-Null
Invoke-Step "desktop cargo check" { corepack pnpm --dir apps/desktop run check }
Invoke-Step "desktop cargo tests" { corepack pnpm --dir apps/desktop run test }
Invoke-Step "Qdrant version" { & $Qdrant --version }

Write-Host ""
Write-Host "NEXUS AUTOMATED CHECKS PASS" -ForegroundColor Green
Write-Host "Stage-specific manual gates remain authoritative for Research/Action/Evaluation release acceptance."
