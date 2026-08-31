param(
    [switch]$PreserveAsDev
)

$ErrorActionPreference = "Stop"

$ProductDir = Join-Path $env:APPDATA "com.nexusbrain.desktop"
$DevDir = Join-Path $env:APPDATA "com.nexusbrain.desktop-dev"
$Stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss")
$BackupDir = Join-Path $env:APPDATA (
    "com.nexusbrain.desktop.pre-g11-" + $Stamp
)

$Running = @(
    Get-Process "nexus-brain", "nexus-runtime", "qdrant" -ErrorAction SilentlyContinue
)
if ($Running.Count -gt 0) {
    $Summary = $Running |
        Select-Object Id, ProcessName, Path |
        Format-Table -AutoSize |
        Out-String
    throw "Close Nexus Brain and all sidecars before moving AppData.`n$Summary"
}

if (-not (Test-Path $ProductDir -PathType Container)) {
    Write-Host "Production AppData is already absent: $ProductDir" -ForegroundColor Green
    exit 0
}

if ($PreserveAsDev -and -not (Test-Path $DevDir)) {
    Move-Item -LiteralPath $ProductDir -Destination $DevDir
    Write-Host "Moved historical development AppData to: $DevDir" -ForegroundColor Green
}
else {
    Move-Item -LiteralPath $ProductDir -Destination $BackupDir
    Write-Host "Backed up historical AppData to: $BackupDir" -ForegroundColor Green
}

if (Test-Path $ProductDir) {
    throw "Production AppData still exists after backup/move: $ProductDir"
}

Write-Host "S11 PRISTINE PRODUCT APPDATA PREP PASS" -ForegroundColor Green
