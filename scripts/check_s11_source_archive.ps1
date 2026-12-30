param(
    [switch]$FromIndex
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
$TempRoot = Join-Path $env:TEMP ("nexus-s11-source-archive-" + [guid]::NewGuid().ToString("N"))
$Archive = Join-Path $TempRoot "source.zip"
$Extracted = Join-Path $TempRoot "source"

$Required = @(
    "release/version.json",
    "requirements/base.txt",
    "requirements/release-win-py312.lock.txt",
    "requirements/release-win-py312.meta.json",
    "packaging/sidecars/runtime_entry.py",
    "packaging/pyinstaller/nexus_runtime.spec",
    "apps/desktop/src-tauri/src/runtime/mod.rs",
    "apps/desktop/src-tauri/src/runtime/layout.rs",
    "apps/desktop/src-tauri/src/runtime/model.rs",
    "apps/desktop/src-tauri/src/runtime/ports.rs",
    "apps/desktop/src-tauri/src/runtime/process.rs",
    "apps/desktop/src-tauri/src/runtime/supervisor.rs",
    "packages/core/src/nexus_core/storage/migrations/env.py",
    "packages/core/src/nexus_core/storage/migrations/versions/20260830_0015_feedback_evaluation_loop.py",
    "packages/core/src/nexus_core/storage/migrations/versions/20261227_0016_research_quality_loop.py",
    "scripts/bootstrap-runtime.ps1",
    "scripts/build_s11_python_runtime.ps1",
    "scripts/verify_s11_python_runtime.ps1",
    "scripts/stage_s11_product_runtime.ps1",
    "scripts/build_s11_product_rc.ps1",
    "scripts/verify_s11_staged_runtime.ps1",
    "scripts/verify_s11_upgrade_snapshot.py",
    "scripts/check_s11_artifact_security.ps1",
    "scripts/check_s11_clean_machine.ps1",
    "scripts/write_s11_release_evidence.py",
    "scripts/check_s11_product_closure.ps1"
)

try {
    New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null
    if ($FromIndex) {
        Write-Host "==> Archive Git index tree (staged snapshot)" -ForegroundColor Cyan
        $Treeish = (& git write-tree).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $Treeish) { throw "git write-tree failed" }
    }
    else {
        Write-Host "==> Archive Git HEAD" -ForegroundColor Cyan
        $Treeish = "HEAD"
    }

    & git archive --format=zip --output=$Archive $Treeish
    if ($LASTEXITCODE -ne 0) { throw "git archive failed" }
    Expand-Archive -Path $Archive -DestinationPath $Extracted

    Write-Host "==> Verify release-critical source inputs" -ForegroundColor Cyan
    $Missing = @()
    foreach ($Relative in $Required) {
        $Candidate = Join-Path $Extracted ($Relative -replace "/", "\")
        if (-not (Test-Path $Candidate)) { $Missing += $Relative }
    }
    if ($Missing.Count -gt 0) {
        throw "Source archive is incomplete:`n - $($Missing -join "`n - ")"
    }

    $Unexpected = @(
        ".venv",
        "node_modules",
        ".env",
        "runtime",
        "build",
        "dist"
    ) | Where-Object { Test-Path (Join-Path $Extracted $_) }
    if ($Unexpected.Count -gt 0) {
        throw "Source archive contains local/generated roots: $($Unexpected -join ', ')"
    }

    Write-Host ""
    Write-Host "S11 SOURCE ARCHIVE CHECK PASS ($Treeish)" -ForegroundColor Green
}
finally {
    Remove-Item $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
