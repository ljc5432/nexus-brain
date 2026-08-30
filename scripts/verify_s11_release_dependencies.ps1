$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BootstrapPython = Join-Path $Root ".venv\Scripts\python.exe"
$Lock = Join-Path $Root "requirements\release-win-py312.lock.txt"

if (-not (Test-Path $BootstrapPython)) { throw ".venv does not exist." }
if (-not (Test-Path $Lock)) { throw "S11 release lock is missing. Run scripts\freeze_s11_release_dependencies.ps1 first." }

$PythonSeries = (& $BootstrapPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($PythonSeries -ne "3.12") { throw "Verification requires Python 3.12; current series is $PythonSeries" }

$TempRoot = Join-Path $env:TEMP ("nexus-brain-s11-lock-verify-" + [guid]::NewGuid().ToString("N"))
$VerifyVenv = Join-Path $TempRoot "verify-venv"

try {
    New-Item -ItemType Directory -Path $TempRoot | Out-Null

    Write-Host "==> Validate release lock metadata and structure" -ForegroundColor Cyan
    & $BootstrapPython scripts\check_s11_release_dependencies.py
    if ($LASTEXITCODE -ne 0) { throw "Release dependency contract check failed" }

    Write-Host "==> Create second clean Python 3.12 verification environment" -ForegroundColor Cyan
    & $BootstrapPython -m venv $VerifyVenv
    if ($LASTEXITCODE -ne 0) { throw "Creating verification environment failed" }

    $VerifyPython = Join-Path $VerifyVenv "Scripts\python.exe"

    Write-Host "==> Install exact release lock with dependency resolution disabled" -ForegroundColor Cyan
    & $VerifyPython -m pip install --disable-pip-version-check --no-deps -r $Lock
    if ($LASTEXITCODE -ne 0) { throw "Installing release lock failed" }

    Write-Host "==> Prove the lock is dependency-complete" -ForegroundColor Cyan
    & $VerifyPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw "Release lock is incomplete or inconsistent" }

    Write-Host "==> Runtime dependency import smoke" -ForegroundColor Cyan
    $ImportSmoke = @'
import aiosqlite
import alembic
import defusedxml
import docling
import fastapi
import httpx
import keyring
import langgraph
import openpyxl
import platformdirs
import pydantic
import pydantic_settings
import pypdf
import sqlalchemy
import uvicorn
import multipart

print("runtime dependency imports: PASS")
'@

    $ImportSmokePath = Join-Path $TempRoot "runtime_dependency_import_smoke.py"
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($ImportSmokePath, $ImportSmoke, $Utf8NoBom)

    & $VerifyPython $ImportSmokePath
    if ($LASTEXITCODE -ne 0) { throw "Runtime dependency import smoke failed" }

    Write-Host ""
    Write-Host "S11 RELEASE DEPENDENCY CLEAN-ENV VERIFY PASS" -ForegroundColor Green
}
finally {
    if (Test-Path $TempRoot) {
        Remove-Item $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
