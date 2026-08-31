from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "scripts" / "build_s11_product_rc.ps1"
PREFLIGHT = ROOT / "scripts" / "prepare_s11_tauri_nsis.ps1"

NSIS_SHA1_PARTS = (
    "EF7FF767",
    "E5CBD9ED",
    "D22ADD3A",
    "32C9B8F4",
    "500BB10D",
)
UTILS_SHA1_PARTS = (
    "75197FEE",
    "3C6A814F",
    "E035788D",
    "1C34EAD3",
    "9349B860",
)


def test_s11_product_build_uses_local_tauri_cli_and_nsis_preflight() -> None:
    source = BUILD.read_text(encoding="utf-8")

    assert "prepare_s11_tauri_nsis.ps1" in source
    assert "node_modules\\.bin\\tauri.cmd" in source
    assert "pnpm --dir apps/desktop exec tauri" not in source
    assert "& $TauriCli build --bundles nsis" in source


def test_s11_nsis_prefetch_pins_tauri_expected_assets_and_segmented_hashes() -> None:
    source = PREFLIGHT.read_text(encoding="utf-8")

    assert "nsis-3.11.zip" in source
    assert "nsis_tauri_utils-v0.5.3" in source
    assert "$NsisSha1Parts" in source
    assert "$UtilsSha1Parts" in source
    assert "$NsisSha1 = $NsisSha1Parts -join" in source
    assert "$UtilsSha1 = $UtilsSha1Parts -join" in source

    for part in NSIS_SHA1_PARTS:
        assert f'"{part}"' in source
    for part in UTILS_SHA1_PARTS:
        assert f'"{part}"' in source

    assert 'Join-Path $env:LOCALAPPDATA "tauri"' in source
