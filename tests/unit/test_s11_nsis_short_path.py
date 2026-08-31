from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "scripts" / "build_s11_product_rc.ps1"


def test_s11_nsis_build_uses_short_runtime_staging_without_pruning_licenses() -> None:
    source = BUILD.read_text(encoding="utf-8")

    assert 'Join-Path $DriveRoot "nbrt"' in source
    assert "robocopy.exe" in source
    assert "/MIR" in source
    assert '$Resources[$SourceKey] = "runtime/"' in source
    assert "OriginalTauriConfig" in source
    assert "Restore the tracked source config byte-for-byte" in source

    lowered = source.lower()
    assert "remove-item *license" not in lowered
    assert "exclude*license" not in lowered


def test_s11_nsis_build_keeps_conservative_source_path_budget() -> None:
    source = BUILD.read_text(encoding="utf-8")

    assert "$Longest.FullName.Length -ge 220" in source
    assert "sufficiently short NSIS runtime staging directory" in source
