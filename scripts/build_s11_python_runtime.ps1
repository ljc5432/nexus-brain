$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BootstrapPython = Join-Path $Root ".venv\Scripts\python.exe"
$Lock = Join-Path $Root "requirements\release-win-py312.lock.txt"
$Spec = Join-Path $Root "packaging\pyinstaller\nexus_runtime.spec"
$BuildRoot = Join-Path $Root "build\s11"
$BuildVenv = Join-Path $BuildRoot "pyinstaller-venv"
$RuntimeRoot = Join-Path $BuildRoot "runtime"
$WorkRoot = Join-Path $BuildRoot "pyinstaller-work"
$DistRuntime = Join-Path $RuntimeRoot "python"
$PyInstallerVersion = "6.22.2"

if (-not (Test-Path $BootstrapPython)) { throw ".venv does not exist." }
if (-not (Test-Path $Lock)) { throw "S11 release lock is missing." }

$PythonSeries = (& $BootstrapPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($PythonSeries -ne "3.12") { throw "S11 packaged runtime requires Python 3.12." }

Write-Host "==> Validate release dependency contract" -ForegroundColor Cyan
& $BootstrapPython scripts\check_s11_release_dependencies.py
if ($LASTEXITCODE -ne 0) { throw "Release dependency contract failed" }

if (Test-Path $BuildVenv) { Remove-Item $BuildVenv -Recurse -Force }
if (Test-Path $DistRuntime) { Remove-Item $DistRuntime -Recurse -Force }
if (Test-Path $WorkRoot) { Remove-Item $WorkRoot -Recurse -Force }
New-Item -ItemType Directory -Force -Path $BuildRoot | Out-Null
New-Item -ItemType Directory -Force -Path $RuntimeRoot | Out-Null

Write-Host "==> Create isolated PyInstaller build environment" -ForegroundColor Cyan
& $BootstrapPython -m venv $BuildVenv
if ($LASTEXITCODE -ne 0) { throw "Creating PyInstaller build environment failed" }
$BuildPython = Join-Path $BuildVenv "Scripts\python.exe"

Write-Host "==> Install exact runtime lock" -ForegroundColor Cyan
& $BuildPython -m pip install --disable-pip-version-check --no-deps -r $Lock
if ($LASTEXITCODE -ne 0) { throw "Installing exact runtime lock failed" }

Write-Host "==> Install pinned packaging tool" -ForegroundColor Cyan
& $BuildPython -m pip install --disable-pip-version-check "pyinstaller==$PyInstallerVersion"
if ($LASTEXITCODE -ne 0) { throw "Installing PyInstaller failed" }
& $BuildPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build environment is inconsistent" }

Write-Host "==> Build shared API/Worker Python runtime" -ForegroundColor Cyan
Push-Location $Root
try {
    & $BuildPython -m PyInstaller --clean --noconfirm --distpath $RuntimeRoot --workpath $WorkRoot $Spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller runtime build failed" }
}
finally {
    Pop-Location
}

$Exe = Join-Path $DistRuntime "nexus-runtime.exe"
if (-not (Test-Path $Exe)) { throw "Packaged runtime executable missing: $Exe" }

$Hash = (Get-FileHash $Exe -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host ""
Write-Host "S11 PYTHON RUNTIME BUILD PASS" -ForegroundColor Green
Write-Host "Runtime: $DistRuntime"
Write-Host "Executable SHA256: $Hash"
