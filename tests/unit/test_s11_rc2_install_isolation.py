from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "packaging" / "pyinstaller" / "nexus_runtime.spec"
ENTRY = ROOT / "packaging" / "sidecars" / "runtime_entry.py"
CLEAN = ROOT / "scripts" / "check_s11_clean_machine.ps1"
LAYOUT = ROOT / "apps" / "desktop" / "src-tauri" / "src" / "runtime" / "layout.rs"


def test_pyinstaller_collects_windows_keyring_backend() -> None:
    source = SPEC.read_text(encoding="utf-8")

    assert '"keyring"' in source
    assert '"win32ctypes"' in source
    assert '"keyring.backends.Windows"' in source
    assert '"win32ctypes.pywin32.win32cred"' in source


def test_packaged_runtime_exposes_credential_smoke() -> None:
    spec = importlib.util.spec_from_file_location("nexus_runtime_entry", ENTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    source = ENTRY.read_text(encoding="utf-8")
    assert '"credential-smoke"' in source
    assert callable(module.run_credential_smoke)


def test_clean_machine_gate_requires_pristine_appdata_and_credential_store() -> None:
    source = CLEAN.read_text(encoding="utf-8")

    assert "requires pristine production AppData" in source
    assert '"credential-smoke"' in source
    assert "credential_store_ready = $true" in source
    assert "fresh_data_dir = $true" in source


def test_development_runtime_uses_separate_appdata_namespace() -> None:
    source = LAYOUT.read_text(encoding="utf-8")

    assert 'format!("{name}-dev")' in source
    assert "RuntimeMode::Packaged" in source
