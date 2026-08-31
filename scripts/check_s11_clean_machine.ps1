param(
    [Parameter(Mandatory = $true)]
    [string]$AppExe,
    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,
    [string]$DataDir = "$env:APPDATA\com.nexusbrain.desktop",
    [string]$EvidencePath = ".\clean-machine.json",
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $AppExe -PathType Leaf)) {
    throw "Installed Nexus Brain executable not found: $AppExe"
}
if (-not (Test-Path $InstallerPath -PathType Leaf)) {
    throw "Installer not found: $InstallerPath"
}

function Wait-File {
    param([string]$Path, [int]$Seconds)

    $Deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $Deadline) {
        if (Test-Path $Path) {
            return
        }
        Start-Sleep -Milliseconds 300
    }
    throw "Timed out waiting for $Path"
}

function Wait-Json {
    param([string]$Url, [int]$Seconds)

    $Deadline = (Get-Date).AddSeconds($Seconds)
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

if (Test-Path $DataDir -PathType Container) {
    $Existing = Get-ChildItem -LiteralPath $DataDir -Force -ErrorAction Stop |
        Select-Object -First 1
    if ($null -ne $Existing) {
        throw (
            "Clean-machine G11 requires pristine production AppData, but existing state was found: " +
            $DataDir +
            ". Back it up/move it aside or use a clean Windows user/VM."
        )
    }
}

$InstallerSha256 = (
    Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256
).Hash.ToLowerInvariant()

$BeforePython = @(
    Get-Process "nexus-runtime" -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Id
)
$BeforeQdrant = @(
    Get-Process "qdrant" -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Id
)

$RuntimeJson = Join-Path $DataDir "runtime\runtime.json"
$App = Start-Process -FilePath $AppExe -PassThru

try {
    Wait-File $RuntimeJson $TimeoutSeconds
    $Runtime = Get-Content $RuntimeJson -Raw | ConvertFrom-Json

    $ApiReady = Wait-Json ($Runtime.api + "/health/ready") $TimeoutSeconds
    $WorkerReady = Wait-Json ($Runtime.worker + "/health/ready") $TimeoutSeconds
    $QdrantReady = Wait-Json ($Runtime.qdrant + "/readyz") $TimeoutSeconds
    $Version = Wait-Json ($Runtime.api + "/version") $TimeoutSeconds

    if (-not $ApiReady.ready) {
        throw "Installed API is not ready"
    }
    if (-not $WorkerReady.ready) {
        throw "Installed Worker is not ready"
    }
    if ($null -eq $QdrantReady) {
        throw "Installed Qdrant is not ready"
    }
    if (-not $Version.version) {
        throw "Installed API did not expose release version identity"
    }

    $AfterPython = @(
        Get-Process "nexus-runtime" -ErrorAction SilentlyContinue |
            Where-Object { $BeforePython -notcontains $_.Id }
    )
    $AfterQdrant = @(
        Get-Process "qdrant" -ErrorAction SilentlyContinue |
            Where-Object { $BeforeQdrant -notcontains $_.Id }
    )

    if ($AfterPython.Count -lt 2) {
        throw "Installed app did not start both packaged Python sidecars"
    }
    if ($AfterQdrant.Count -lt 1) {
        throw "Installed app did not start packaged Qdrant"
    }

    $RuntimeExe = [string]$AfterPython[0].Path
    if (-not (Test-Path $RuntimeExe -PathType Leaf)) {
        throw "Could not resolve installed nexus-runtime.exe path"
    }

    Write-Host "==> Installed Windows credential-store smoke" -ForegroundColor Cyan
    & $RuntimeExe "credential-smoke"
    if ($LASTEXITCODE -ne 0) {
        throw "Installed Windows credential store smoke failed with exit code $LASTEXITCODE"
    }

    $DatabasePath = Join-Path $DataDir "database\nexus-brain.db"
    if (-not (Test-Path $DatabasePath -PathType Leaf)) {
        throw "Fresh installed runtime did not create its production SQLite database"
    }

    Write-Host "==> Close installed Desktop and verify child cleanup" -ForegroundColor Cyan
    $Closed = $App.CloseMainWindow()
    if ($Closed) {
        $App.WaitForExit(15000) | Out-Null
    }
    if (-not $App.HasExited) {
        Stop-Process -Id $App.Id -Force
        $App.WaitForExit(10000) | Out-Null
    }

    $AfterPythonIds = @($AfterPython | Select-Object -ExpandProperty Id)
    $AfterQdrantIds = @($AfterQdrant | Select-Object -ExpandProperty Id)
    $RemainingPython = @()
    $RemainingQdrant = @()
    $Deadline = (Get-Date).AddSeconds(20)

    do {
        $RemainingPython = @(
            Get-Process "nexus-runtime" -ErrorAction SilentlyContinue |
                Where-Object { $AfterPythonIds -contains $_.Id }
        )
        $RemainingQdrant = @(
            Get-Process "qdrant" -ErrorAction SilentlyContinue |
                Where-Object { $AfterQdrantIds -contains $_.Id }
        )
        if ($RemainingPython.Count -eq 0 -and $RemainingQdrant.Count -eq 0) {
            break
        }
        Start-Sleep -Milliseconds 300
    } while ((Get-Date) -lt $Deadline)

    if ($RemainingPython.Count -ne 0 -or $RemainingQdrant.Count -ne 0) {
        throw "Installed child processes survived Desktop exit"
    }

    $Evidence = [ordered]@{
        status = "PASS"
        kind = "clean-machine"
        installer_sha256 = $InstallerSha256
        product_version = [string]$Version.version
        git_commit = [string]$Version.git_commit
        build_time_utc = [string]$Version.build_time_utc
        app_exe = (Resolve-Path $AppExe).Path
        data_dir = $DataDir
        fresh_data_dir = $true
        fresh_database_created = $true
        credential_store_ready = $true
        api_ready = $true
        worker_ready = $true
        qdrant_ready = $true
        packaged_python_processes = $AfterPython.Count
        packaged_qdrant_processes = $AfterQdrant.Count
        child_cleanup = $true
        observed_at_utc = (Get-Date).ToUniversalTime().ToString("o")
    }

    $Evidence | ConvertTo-Json -Depth 4 |
        Set-Content -Path $EvidencePath -Encoding utf8

    Write-Host "S11 CLEAN-MACHINE G11 SMOKE PASS" -ForegroundColor Green
    Write-Host "Installer SHA256: $InstallerSha256"
}
finally {
    if (-not $App.HasExited) {
        Stop-Process -Id $App.Id -Force -ErrorAction SilentlyContinue
    }
}
