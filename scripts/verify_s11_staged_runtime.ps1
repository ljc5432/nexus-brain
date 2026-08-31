$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RuntimeRoot = Join-Path $Root "build\s11\runtime"
$RuntimeExe = Join-Path $RuntimeRoot "python\nexus-runtime.exe"
$QdrantExe = Join-Path $RuntimeRoot "qdrant\qdrant.exe"
$Release = Get-Content (Join-Path $Root "release\version.json") -Raw | ConvertFrom-Json
$EvidenceRoot = Join-Path $Root "build\s11\evidence"
$EvidencePath = Join-Path $EvidenceRoot "staged-runtime.json"

if (-not (Test-Path $RuntimeExe -PathType Leaf)) {
    throw "Packaged Python runtime is missing."
}
if (-not (Test-Path $QdrantExe -PathType Leaf)) {
    throw "Staged Qdrant runtime is missing."
}

function Get-FreePort {
    $Listener = [System.Net.Sockets.TcpListener]::new(
        [System.Net.IPAddress]::Loopback,
        0
    )
    $Listener.Start()
    try {
        return ([System.Net.IPEndPoint]$Listener.LocalEndpoint).Port
    }
    finally {
        $Listener.Stop()
    }
}

function Wait-Json {
    param(
        [string]$Url,
        [int]$TimeoutSeconds = 45
    )

    $Deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            return Invoke-RestMethod -Uri $Url -TimeoutSec 2
        }
        catch {
            Start-Sleep -Milliseconds 250
        }
    } while ((Get-Date) -lt $Deadline)

    throw "Timed out waiting for $Url"
}

$TempRoot = Join-Path $env:TEMP (
    "nexus-s11-staged-runtime-" + [guid]::NewGuid().ToString("N")
)
$Token = [guid]::NewGuid().ToString()
$ApiPort = Get-FreePort
$WorkerPort = Get-FreePort
$QdrantHttpPort = Get-FreePort
$QdrantGrpcPort = Get-FreePort
$QdrantUrl = "http://127.0.0.1:$QdrantHttpPort"
$BuildCommit = (& git -C $Root rev-parse HEAD).Trim()
$BuildTime = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")

New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null
New-Item -ItemType Directory -Force -Path $EvidenceRoot | Out-Null
New-Item -ItemType Directory -Force -Path (
    Join-Path $TempRoot "vector\qdrant\storage"
) | Out-Null
New-Item -ItemType Directory -Force -Path (
    Join-Path $TempRoot "vector\qdrant\snapshots"
) | Out-Null

$Qdrant = $null
$Api = $null
$Worker = $null

$Names = @(
    "NEXUS_PROFILE",
    "NEXUS_API_HOST",
    "NEXUS_API_PORT",
    "NEXUS_WORKER_HOST",
    "NEXUS_WORKER_PORT",
    "NEXUS_DATA_DIR",
    "NEXUS_RUNTIME_TOKEN",
    "NEXUS_QDRANT_URL",
    "NEXUS_BUILD_COMMIT",
    "NEXUS_BUILD_TIME_UTC",
    "QDRANT__SERVICE__HOST",
    "QDRANT__SERVICE__HTTP_PORT",
    "QDRANT__SERVICE__GRPC_PORT",
    "QDRANT__STORAGE__STORAGE_PATH",
    "QDRANT__STORAGE__SNAPSHOTS_PATH",
    "QDRANT__TELEMETRY_DISABLED"
)
$OldEnvironment = @{}
foreach ($Name in $Names) {
    $OldEnvironment[$Name] = [Environment]::GetEnvironmentVariable(
        $Name,
        "Process"
    )
}

try {
    Write-Host "==> Verify staged Windows credential store" -ForegroundColor Cyan
    & $RuntimeExe "credential-smoke"
    if ($LASTEXITCODE -ne 0) {
        throw "Staged Windows credential store smoke failed with exit code $LASTEXITCODE"
    }

    [Environment]::SetEnvironmentVariable(
        "QDRANT__SERVICE__HOST",
        "127.0.0.1",
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "QDRANT__SERVICE__HTTP_PORT",
        [string]$QdrantHttpPort,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "QDRANT__SERVICE__GRPC_PORT",
        [string]$QdrantGrpcPort,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "QDRANT__STORAGE__STORAGE_PATH",
        (Join-Path $TempRoot "vector\qdrant\storage"),
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "QDRANT__STORAGE__SNAPSHOTS_PATH",
        (Join-Path $TempRoot "vector\qdrant\snapshots"),
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "QDRANT__TELEMETRY_DISABLED",
        "true",
        "Process"
    )

    Write-Host "==> Start staged Qdrant" -ForegroundColor Cyan
    $Qdrant = Start-Process -FilePath $QdrantExe -PassThru -WindowStyle Hidden
    $null = Wait-Json "$QdrantUrl/readyz"

    foreach ($Name in @(
        "QDRANT__SERVICE__HOST",
        "QDRANT__SERVICE__HTTP_PORT",
        "QDRANT__SERVICE__GRPC_PORT",
        "QDRANT__STORAGE__STORAGE_PATH",
        "QDRANT__STORAGE__SNAPSHOTS_PATH",
        "QDRANT__TELEMETRY_DISABLED"
    )) {
        [Environment]::SetEnvironmentVariable(
            $Name,
            $OldEnvironment[$Name],
            "Process"
        )
    }

    [Environment]::SetEnvironmentVariable("NEXUS_PROFILE", "prod", "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_DATA_DIR", $TempRoot, "Process")
    [Environment]::SetEnvironmentVariable(
        "NEXUS_RUNTIME_TOKEN",
        $Token,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "NEXUS_QDRANT_URL",
        $QdrantUrl,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "NEXUS_BUILD_COMMIT",
        $BuildCommit,
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "NEXUS_BUILD_TIME_UTC",
        $BuildTime,
        "Process"
    )

    Write-Host "==> Start staged API" -ForegroundColor Cyan
    [Environment]::SetEnvironmentVariable(
        "NEXUS_API_HOST",
        "127.0.0.1",
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "NEXUS_API_PORT",
        [string]$ApiPort,
        "Process"
    )
    $Api = Start-Process `
        -FilePath $RuntimeExe `
        -ArgumentList "api" `
        -PassThru `
        -WindowStyle Hidden

    $ApiReady = Wait-Json "http://127.0.0.1:$ApiPort/health/ready"
    if (-not $ApiReady.ready) {
        throw "Staged API did not become ready"
    }

    $Version = Invoke-RestMethod "http://127.0.0.1:$ApiPort/version"
    if ($Version.version -ne $Release.version) {
        throw "Staged API version mismatch"
    }
    if ($Version.git_commit -ne $BuildCommit) {
        throw "Staged API commit provenance mismatch"
    }

    $Headers = @{ "X-Nexus-Runtime-Token" = $Token }
    $Storage = Invoke-RestMethod `
        -Uri "http://127.0.0.1:$ApiPort/api/v1/storage/status" `
        -Headers $Headers
    if ($Storage.migration_revision -ne $Release.schema_head) {
        throw "Fresh staged runtime migration head mismatch"
    }

    Write-Host "==> Start staged Worker with Qdrant enabled" -ForegroundColor Cyan
    [Environment]::SetEnvironmentVariable(
        "NEXUS_WORKER_HOST",
        "127.0.0.1",
        "Process"
    )
    [Environment]::SetEnvironmentVariable(
        "NEXUS_WORKER_PORT",
        [string]$WorkerPort,
        "Process"
    )
    $Worker = Start-Process `
        -FilePath $RuntimeExe `
        -ArgumentList "worker" `
        -PassThru `
        -WindowStyle Hidden

    $WorkerReady = Wait-Json "http://127.0.0.1:$WorkerPort/health/ready"
    if (-not $WorkerReady.ready) {
        throw "Staged Worker did not become ready"
    }
    if (
        -not $WorkerReady.ingestion_enabled -or
        -not $WorkerReady.research_enabled -or
        -not $WorkerReady.action_enabled
    ) {
        throw "Staged Worker did not enable Qdrant-backed loops"
    }

    Write-Host "==> Graceful sidecar shutdown" -ForegroundColor Cyan
    Invoke-RestMethod `
        -Method Post `
        -Uri "http://127.0.0.1:$WorkerPort/runtime/shutdown" `
        -Headers $Headers | Out-Null
    Invoke-RestMethod `
        -Method Post `
        -Uri "http://127.0.0.1:$ApiPort/runtime/shutdown" `
        -Headers $Headers | Out-Null

    if (-not $Worker.WaitForExit(15000)) {
        throw "Worker failed graceful shutdown"
    }
    if (-not $Api.WaitForExit(15000)) {
        throw "API failed graceful shutdown"
    }

    Stop-Process -Id $Qdrant.Id -Force -ErrorAction Stop
    $Qdrant.WaitForExit(10000) | Out-Null

    $Evidence = [ordered]@{
        status = "PASS"
        kind = "staged-runtime"
        product_version = $Release.version
        schema_head = $Release.schema_head
        qdrant_version = $Release.qdrant_version
        git_commit = $BuildCommit
        fresh_data_dir = $true
        credential_store_ready = $true
        qdrant_ready = $true
        api_ready = $true
        worker_ready = $true
        worker_qdrant_loops_enabled = $true
        graceful_shutdown = $true
        observed_at_utc = (Get-Date).ToUniversalTime().ToString("o")
    }
    $Evidence | ConvertTo-Json -Depth 4 |
        Set-Content -Path $EvidencePath -Encoding utf8

    Write-Host "S11 STAGED PRODUCT RUNTIME VERIFY PASS" -ForegroundColor Green
}
finally {
    foreach ($Name in $OldEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable(
            $Name,
            $OldEnvironment[$Name],
            "Process"
        )
    }

    foreach ($Process in @($Worker, $Api, $Qdrant)) {
        if ($null -ne $Process -and -not $Process.HasExited) {
            Stop-Process -Id $Process.Id -Force -ErrorAction SilentlyContinue
        }
    }

    Remove-Item $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
