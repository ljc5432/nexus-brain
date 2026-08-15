$ErrorActionPreference = "Stop"

# S1 development dependency. S11 will bundle the same runtime as an application sidecar,
# so end users will never run this script.
$QdrantVersion = "1.19.0"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$InstallDir = Join-Path $Root "vendor\qdrant\$QdrantVersion"
$Exe = Join-Path $InstallDir "qdrant.exe"

if (Test-Path $Exe) {
    Write-Host "Qdrant $QdrantVersion already installed: $Exe" -ForegroundColor Green
    & $Exe --version
    exit 0
}

$Url = "https://github.com/qdrant/qdrant/releases/download/v$QdrantVersion/qdrant-x86_64-pc-windows-msvc.zip"
$Temp = Join-Path $env:TEMP "nexus-qdrant-$QdrantVersion.zip"

Write-Host "Downloading Qdrant $QdrantVersion..." -ForegroundColor Cyan
Invoke-WebRequest -Uri $Url -OutFile $Temp

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Expand-Archive -Path $Temp -DestinationPath $InstallDir -Force
Remove-Item $Temp -Force -ErrorAction SilentlyContinue

$Found = Get-ChildItem -Path $InstallDir -Filter qdrant.exe -Recurse | Select-Object -First 1
if (-not $Found) {
    throw "Qdrant archive did not contain qdrant.exe"
}
if ($Found.FullName -ne $Exe) {
    Copy-Item $Found.FullName $Exe -Force
}

Write-Host "Qdrant ready: $Exe" -ForegroundColor Green
& $Exe --version
