from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WRITER = ROOT / "scripts" / "write_s11_release_evidence.py"
CLOSURE = ROOT / "scripts" / "check_s11_product_closure.ps1"
CLEAN = ROOT / "scripts" / "check_s11_clean_machine.ps1"


def _load_writer():
    spec = importlib.util.spec_from_file_location("release_evidence", WRITER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_evidence_rejects_clean_machine_hash_mismatch() -> None:
    module = _load_writer()

    clean = {
        "status": "PASS",
        "installer_sha256": "b" * 64,
        "product_version": "1.0.0-rc.1",
    }

    try:
        module.validate_artifact_binding(
            installer_hash="a" * 64,
            release_version="1.0.0-rc.1",
            build=None,
            clean=clean,
        )
    except RuntimeError as exc:
        assert "different installer" in str(exc)
    else:
        raise AssertionError("Expected exact-artifact hash mismatch to fail")


def test_finalization_mode_does_not_rebuild_product() -> None:
    source = CLOSURE.read_text(encoding="utf-8")

    assert "FinalizeExistingArtifact" in source
    assert "Finalize existing exact RC artifact" in source
    assert "build_s11_product_rc.ps1" in source


def test_clean_machine_evidence_records_installer_hash() -> None:
    source = CLEAN.read_text(encoding="utf-8")

    assert "InstallerPath" in source
    assert "installer_sha256" in source
    assert "Get-FileHash" in source
    assert 'Wait-Json ($Runtime.api + "/version")' in source
