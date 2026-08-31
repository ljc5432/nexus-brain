param(
    [string]$UpgradeDataDir = "",
    [string]$CleanMachineEvidence = "",
    [switch]$RequireFinalEvidence,
    [switch]$FinalizeExistingArtifact
)

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$EvidenceRoot = Join-Path $Root "build\s11\evidence"
$Release = Get-Content (Join-Path $Root "release\version.json") -Raw |
    ConvertFrom-Json
$Installer = Join-Path $Root (
    "build\s11\artifacts\Nexus-Brain-Setup-" +
    $Release.version +
    "-x64.exe"
)

Set-Location $Root

if ($FinalizeExistingArtifact) {
    Write-Host "==> Finalize existing exact RC artifact" -ForegroundColor Cyan
    if (-not (Test-Path $Installer -PathType Leaf)) {
        throw "Existing RC installer is missing: $Installer"
    }
    if (-not (Test-Path (Join-Path $EvidenceRoot "product-build.json"))) {
        throw "Existing product-build evidence is missing."
    }
    if (-not (Test-Path (Join-Path $EvidenceRoot "staged-runtime.json"))) {
        throw "Existing staged-runtime evidence is missing."
    }
}
else {
    Write-Host "==> Repository automated gate" -ForegroundColor Cyan
    .\scripts\check.ps1

    Write-Host "==> Build S11 product RC" -ForegroundColor Cyan
    .\scripts\build_s11_product_rc.ps1
}

if ($UpgradeDataDir) {
    Write-Host "==> Non-destructive existing-AppData upgrade snapshot" `
        -ForegroundColor Cyan
    .\scripts\verify_s11_upgrade_snapshot.ps1 -SourceDataDir $UpgradeDataDir
}
elseif (-not (Test-Path (Join-Path $EvidenceRoot "upgrade-snapshot.json"))) {
    Write-Host "==> Upgrade snapshot evidence is pending" -ForegroundColor Yellow
}

if ($CleanMachineEvidence) {
    if (-not (Test-Path $CleanMachineEvidence -PathType Leaf)) {
        throw "Clean-machine evidence file not found: $CleanMachineEvidence"
    }
    New-Item -ItemType Directory -Force -Path $EvidenceRoot | Out-Null
    Copy-Item `
        -LiteralPath $CleanMachineEvidence `
        -Destination (Join-Path $EvidenceRoot "clean-machine.json") `
        -Force
}

Write-Host "==> Final artifact security" -ForegroundColor Cyan
.\scripts\check_s11_artifact_security.ps1

Write-Host "==> Write exact-artifact release manifest / G11 report" `
    -ForegroundColor Cyan
$WriterArgs = @(
    "scripts\write_s11_release_evidence.py",
    "--root",
    $Root
)
if ($RequireFinalEvidence) {
    $WriterArgs += "--require-final-evidence"
}

& $Python @WriterArgs
if ($LASTEXITCODE -ne 0) {
    throw "S11 release evidence failed"
}

if ($RequireFinalEvidence) {
    Write-Host ""
    Write-Host "S11 PRODUCT CLOSURE / G11 RC PASS" -ForegroundColor Green
}
else {
    Write-Host ""
    Write-Host "S11 PRODUCT CLOSURE AUTOMATED PASS" -ForegroundColor Green
    Write-Host (
        "Final G11 remains pending until upgrade + exact-installer " +
        "clean-machine evidence are both present."
    ) -ForegroundColor Yellow
}
