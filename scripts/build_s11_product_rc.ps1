param(
    [switch]$SkipFoundation,
    [switch]$SkipNsisPreflight
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Release = Get-Content (Join-Path $Root "release\version.json") -Raw | ConvertFrom-Json
$ArtifactRoot = Join-Path $Root "build\s11\artifacts"
$EvidenceRoot = Join-Path $Root "build\s11\evidence"
$RuntimeRoot = Join-Path $Root "build\s11\runtime"
$DesktopRoot = Join-Path $Root "apps\desktop"
$TauriRoot = Join-Path $DesktopRoot "src-tauri"
$TauriConfigPath = Join-Path $TauriRoot "tauri.conf.json"
$NsisRoot = Join-Path $TauriRoot "target\release\bundle\nsis"

function Resolve-TauriCli {
    $Candidates = @(
        (Join-Path $DesktopRoot "node_modules\.bin\tauri.cmd"),
        (Join-Path $Root "node_modules\.bin\tauri.cmd")
    )

    foreach ($Candidate in $Candidates) {
        if (Test-Path $Candidate -PathType Leaf) {
            return (Resolve-Path $Candidate).Path
        }
    }

    throw (
        "Local Tauri CLI was not found. Run " +
        "'corepack pnpm install --frozen-lockfile' at the repository root, then retry."
    )
}

function New-ShortBundleRuntime {
    param(
        [Parameter(Mandatory = $true)]
        [string]$SourceRuntime
    )

    if (-not (Test-Path $SourceRuntime -PathType Container)) {
        throw "Staged product runtime is missing: $SourceRuntime"
    }

    $DriveRoot = [System.IO.Path]::GetPathRoot($Root)
    $Candidates = @(
        (Join-Path $DriveRoot "nbrt"),
        (Join-Path $env:TEMP "nbrt")
    )

    foreach ($CandidateRoot in $Candidates) {
        try {
            if (Test-Path $CandidateRoot) {
                Remove-Item $CandidateRoot -Recurse -Force
            }
            New-Item -ItemType Directory -Force -Path $CandidateRoot | Out-Null

            $ShortRuntime = Join-Path $CandidateRoot "runtime"
            Write-Host "Copying runtime to short NSIS staging path: $ShortRuntime" `
                -ForegroundColor Cyan

            & robocopy.exe `
                $SourceRuntime `
                $ShortRuntime `
                /MIR `
                /COPY:DAT `
                /DCOPY:DAT `
                /R:2 `
                /W:1 `
                /NFL `
                /NDL `
                /NJH `
                /NJS `
                /NP

            $RoboCode = $LASTEXITCODE
            if ($RoboCode -gt 7) {
                throw "robocopy failed with exit code $RoboCode"
            }

            $RuntimeExe = Join-Path $ShortRuntime "python\nexus-runtime.exe"
            $QdrantExe = Join-Path $ShortRuntime "qdrant\qdrant.exe"
            if (-not (Test-Path $RuntimeExe -PathType Leaf)) {
                throw "Short runtime copy is missing nexus-runtime.exe"
            }
            if (-not (Test-Path $QdrantExe -PathType Leaf)) {
                throw "Short runtime copy is missing qdrant.exe"
            }

            $Longest = Get-ChildItem $ShortRuntime -Recurse -Force -File |
                Sort-Object { $_.FullName.Length } -Descending |
                Select-Object -First 1

            if ($null -eq $Longest) {
                throw "Short runtime copy is empty"
            }

            Write-Host (
                "Longest NSIS source path: " +
                $Longest.FullName.Length +
                " chars"
            )

            # Keep a conservative margin below the traditional Windows MAX_PATH
            # boundary used by packaging tools such as makensis.
            if ($Longest.FullName.Length -ge 220) {
                throw (
                    "Short runtime staging is still too deep for reliable NSIS packaging: " +
                    $Longest.FullName
                )
            }

            return [pscustomobject]@{
                Root = $CandidateRoot
                Runtime = $ShortRuntime
            }
        }
        catch {
            Write-Warning (
                "Short runtime candidate failed: " +
                $CandidateRoot +
                " - " +
                $_.Exception.Message
            )
            Remove-Item $CandidateRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    throw "Unable to create a sufficiently short NSIS runtime staging directory."
}

function Set-TauriRuntimeResource {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ConfigPath,
        [Parameter(Mandatory = $true)]
        [string]$ShortRuntime
    )

    $Payload = Get-Content $ConfigPath -Raw | ConvertFrom-Json
    $Resources = [ordered]@{}

    # Tauri supports absolute source paths in bundle.resources maps.
    # The target remains `runtime/`, so RuntimeLayout sees the same installed layout.
    $SourceKey = $ShortRuntime.TrimEnd("\", "/") + "\"
    $Resources[$SourceKey] = "runtime/"
    $Payload.bundle.resources = $Resources

    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText(
        $ConfigPath,
        (($Payload | ConvertTo-Json -Depth 100) + "`n"),
        $Utf8NoBom
    )
}

Set-Location $Root

if (-not $SkipFoundation) {
    .\scripts\check_s11_release_build_foundation.ps1
}

Write-Host "==> Stage shared Python/Qdrant product runtime" -ForegroundColor Cyan
.\scripts\stage_s11_product_runtime.ps1 -SkipPythonBuild

Write-Host "==> Product packaging contract" -ForegroundColor Cyan
.\scripts\check_s11_product_packaging.ps1

Write-Host "==> Verify full staged API/Worker/Qdrant lifecycle" -ForegroundColor Cyan
.\scripts\verify_s11_staged_runtime.ps1

Write-Host "==> Artifact/security preflight" -ForegroundColor Cyan
.\scripts\check_s11_artifact_security.ps1

if (-not $SkipNsisPreflight) {
    Write-Host "==> Prepare Tauri NSIS toolchain cache" -ForegroundColor Cyan
    .\scripts\prepare_s11_tauri_nsis.ps1
}

$Commit = (& git rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or -not $Commit) {
    throw "Cannot determine Git commit"
}
$BuildTime = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
$TauriCli = Resolve-TauriCli

Write-Host "==> Local Tauri CLI" -ForegroundColor Cyan
& $TauriCli --version
if ($LASTEXITCODE -ne 0) {
    throw "Local Tauri CLI is not executable: $TauriCli"
}

$OriginalTauriConfig = [System.IO.File]::ReadAllText($TauriConfigPath)
$ShortBundle = $null

$OldCommit = [Environment]::GetEnvironmentVariable("NEXUS_BUILD_COMMIT", "Process")
$OldBuildTime = [Environment]::GetEnvironmentVariable("NEXUS_BUILD_TIME_UTC", "Process")
[Environment]::SetEnvironmentVariable("NEXUS_BUILD_COMMIT", $Commit, "Process")
[Environment]::SetEnvironmentVariable("NEXUS_BUILD_TIME_UTC", $BuildTime, "Process")

try {
    Write-Host "==> Prepare short-path NSIS runtime source" -ForegroundColor Cyan
    $ShortBundle = New-ShortBundleRuntime -SourceRuntime $RuntimeRoot
    Set-TauriRuntimeResource `
        -ConfigPath $TauriConfigPath `
        -ShortRuntime $ShortBundle.Runtime

    Write-Host "==> Tauri production NSIS build" -ForegroundColor Cyan
    Push-Location $DesktopRoot
    try {
        & $TauriCli build --bundles nsis
        if ($LASTEXITCODE -ne 0) {
            throw "Tauri NSIS build failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    # Restore the tracked source config byte-for-byte even when bundling fails.
    [System.IO.File]::WriteAllText(
        $TauriConfigPath,
        $OriginalTauriConfig,
        (New-Object System.Text.UTF8Encoding($false))
    )

    if ($null -ne $ShortBundle -and $ShortBundle.Root) {
        Remove-Item $ShortBundle.Root -Recurse -Force -ErrorAction SilentlyContinue
    }

    [Environment]::SetEnvironmentVariable("NEXUS_BUILD_COMMIT", $OldCommit, "Process")
    [Environment]::SetEnvironmentVariable("NEXUS_BUILD_TIME_UTC", $OldBuildTime, "Process")
}

$Candidates = @(
    Get-ChildItem $NsisRoot -Filter "*.exe" -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending
)
if ($Candidates.Count -eq 0) {
    throw "Tauri NSIS installer was not produced under $NsisRoot"
}

$Installer = $Candidates[0].FullName
New-Item -ItemType Directory -Force -Path $ArtifactRoot | Out-Null
New-Item -ItemType Directory -Force -Path $EvidenceRoot | Out-Null

$NormalizedInstaller = Join-Path $ArtifactRoot (
    "Nexus-Brain-Setup-" + $Release.version + "-x64.exe"
)
Copy-Item $Installer $NormalizedInstaller -Force

$BuildEvidence = [ordered]@{
    status = "PASS"
    kind = "product-build"
    product_version = $Release.version
    release_channel = $Release.channel
    git_commit = $Commit
    build_time_utc = $BuildTime
    schema_head = $Release.schema_head
    qdrant_version = $Release.qdrant_version
    installer = $NormalizedInstaller
    installer_sha256 = (
        Get-FileHash $NormalizedInstaller -Algorithm SHA256
    ).Hash.ToLowerInvariant()
}

$BuildEvidence | ConvertTo-Json -Depth 4 |
    Set-Content -Path (Join-Path $EvidenceRoot "product-build.json") -Encoding utf8

.\scripts\check_s11_artifact_security.ps1

Write-Host ""
Write-Host "S11 PRODUCT RC BUILD PASS" -ForegroundColor Green
Write-Host "Installer: $NormalizedInstaller"
Write-Host "SHA256: $($BuildEvidence.installer_sha256)"
