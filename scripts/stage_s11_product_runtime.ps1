param([switch]$SkipPythonBuild)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Release = Get-Content (Join-Path $Root "release\version.json") -Raw | ConvertFrom-Json
$RuntimeRoot = Join-Path $Root "build\s11\runtime"
$PythonRoot = Join-Path $RuntimeRoot "python"
$QdrantRoot = Join-Path $RuntimeRoot "qdrant"
$QdrantSource = Join-Path $Root ("vendor\qdrant\" + $Release.qdrant_version + "\qdrant.exe")
$Manifest = Join-Path $RuntimeRoot "runtime-manifest.json"
Set-Location $Root
if (-not $SkipPythonBuild) { .\scripts\build_s11_python_runtime.ps1 }
if (-not (Test-Path (Join-Path $PythonRoot "nexus-runtime.exe"))) { throw "Packaged Python runtime is missing: $PythonRoot" }
if (-not (Test-Path $QdrantSource)) { throw "Qdrant $($Release.qdrant_version) is missing. Run scripts\bootstrap-runtime.ps1 first." }
if (Test-Path $QdrantRoot) { Remove-Item $QdrantRoot -Recurse -Force }
New-Item -ItemType Directory -Force -Path $QdrantRoot | Out-Null
Copy-Item $QdrantSource (Join-Path $QdrantRoot "qdrant.exe") -Force
$RuntimeExe = Join-Path $PythonRoot "nexus-runtime.exe"
$QdrantExe = Join-Path $QdrantRoot "qdrant.exe"
$Payload = [ordered]@{
    schema_version = 1
    product_version = $Release.version
    qdrant_version = $Release.qdrant_version
    python_runtime_sha256 = (Get-FileHash $RuntimeExe -Algorithm SHA256).Hash.ToLowerInvariant()
    qdrant_sha256 = (Get-FileHash $QdrantExe -Algorithm SHA256).Hash.ToLowerInvariant()
}
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($Manifest, (($Payload | ConvertTo-Json -Depth 4) + "`n"), $Utf8NoBom)
Write-Host "S11 PRODUCT RUNTIME STAGING PASS" -ForegroundColor Green
