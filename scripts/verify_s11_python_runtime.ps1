$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RuntimeExe = Join-Path $Root "build\s11\runtime\python\nexus-runtime.exe"
$VersionPath = Join-Path $Root "release\version.json"
if (-not (Test-Path $RuntimeExe)) { throw "Packaged Python runtime missing. Run build_s11_python_runtime.ps1 first." }
$Release = Get-Content $VersionPath -Raw | ConvertFrom-Json

function Get-FreePort {
    $Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $Listener.Start()
    try { return ([System.Net.IPEndPoint]$Listener.LocalEndpoint).Port }
    finally { $Listener.Stop() }
}

function Wait-Json {
    param([string]$Url, [hashtable]$Headers = @{}, [int]$TimeoutSeconds = 40)
    $Deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try { return Invoke-RestMethod -Uri $Url -Headers $Headers -TimeoutSec 2 }
        catch { Start-Sleep -Milliseconds 250 }
    } while ((Get-Date) -lt $Deadline)
    throw "Timed out waiting for $Url"
}

$TempRoot = Join-Path $env:TEMP ("nexus-s11-python-runtime-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null
$Token = [guid]::NewGuid().ToString()
$OldEnv = @{}
foreach ($Name in @("NEXUS_PROFILE", "NEXUS_API_HOST", "NEXUS_API_PORT", "NEXUS_WORKER_HOST", "NEXUS_WORKER_PORT", "NEXUS_DATA_DIR", "NEXUS_RUNTIME_TOKEN", "NEXUS_QDRANT_URL", "NEXUS_BUILD_COMMIT", "NEXUS_BUILD_TIME_UTC")) {
    $OldEnv[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
}

try {
    Write-Host "==> Packaged Windows credential-store smoke" -ForegroundColor Cyan
    & $RuntimeExe "credential-smoke"
    if ($LASTEXITCODE -ne 0) {
        throw "Packaged Windows credential store smoke failed with exit code $LASTEXITCODE"
    }

    [Environment]::SetEnvironmentVariable("NEXUS_PROFILE", "prod", "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_DATA_DIR", $TempRoot, "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_RUNTIME_TOKEN", $Token, "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_QDRANT_URL", $null, "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_BUILD_COMMIT", "packaged-smoke", "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_BUILD_TIME_UTC", "2026-08-30T00:00:00Z", "Process")

    Write-Host "==> Packaged API smoke (prod / migrations / version)" -ForegroundColor Cyan
    $ApiPort = Get-FreePort
    [Environment]::SetEnvironmentVariable("NEXUS_API_HOST", "127.0.0.1", "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_API_PORT", [string]$ApiPort, "Process")
    $Api = Start-Process -FilePath $RuntimeExe -ArgumentList "api" -PassThru -WindowStyle Hidden
    try {
        $Ready = Wait-Json "http://127.0.0.1:$ApiPort/health/ready"
        if (-not $Ready.ready) { throw "Packaged API did not report ready" }
        $Version = Invoke-RestMethod "http://127.0.0.1:$ApiPort/version"
        if ($Version.version -ne $Release.version) { throw "Packaged API version mismatch" }
        if ($Version.schema_head -ne $Release.schema_head) { throw "Packaged API schema identity mismatch" }
        if ($Version.git_commit -ne "packaged-smoke") { throw "Packaged API build provenance was not propagated" }
        $Headers = @{ "X-Nexus-Runtime-Token" = $Token }
        $Storage = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/api/v1/storage/status" -Headers $Headers
        if (-not $Storage.ready) { throw "Packaged API storage is not ready" }
        if ($Storage.migration_revision -ne $Release.schema_head) {
            throw "Packaged migration resources failed: $($Storage.migration_revision)"
        }
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$ApiPort/runtime/shutdown" -Headers $Headers | Out-Null
        if (-not $Api.WaitForExit(10000)) { throw "Packaged API did not shut down gracefully" }
    }
    finally {
        if (-not $Api.HasExited) { Stop-Process -Id $Api.Id -Force -ErrorAction SilentlyContinue }
    }

    Write-Host "==> Packaged Worker smoke (prod / no-Qdrant isolated lifecycle)" -ForegroundColor Cyan
    $WorkerPort = Get-FreePort
    [Environment]::SetEnvironmentVariable("NEXUS_WORKER_HOST", "127.0.0.1", "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_WORKER_PORT", [string]$WorkerPort, "Process")
    $Worker = Start-Process -FilePath $RuntimeExe -ArgumentList "worker" -PassThru -WindowStyle Hidden
    try {
        $WorkerReady = Wait-Json "http://127.0.0.1:$WorkerPort/health/ready"
        if (-not $WorkerReady.ready) { throw "Packaged Worker did not report ready" }
        if ($WorkerReady.ingestion_enabled) { throw "Isolated packaged Worker unexpectedly enabled Qdrant work" }
        $WorkerVersion = Invoke-RestMethod "http://127.0.0.1:$WorkerPort/version"
        if ($WorkerVersion.version -ne $Release.version) { throw "Packaged Worker version mismatch" }
        $Headers = @{ "X-Nexus-Runtime-Token" = $Token }
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$WorkerPort/runtime/shutdown" -Headers $Headers | Out-Null
        if (-not $Worker.WaitForExit(10000)) { throw "Packaged Worker did not shut down gracefully" }
    }
    finally {
        if (-not $Worker.HasExited) { Stop-Process -Id $Worker.Id -Force -ErrorAction SilentlyContinue }
    }

    Write-Host ""
    Write-Host "S11 PACKAGED PYTHON RUNTIME VERIFY PASS" -ForegroundColor Green
}
finally {
    foreach ($Name in $OldEnv.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $OldEnv[$Name], "Process")
    }
    Remove-Item $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
