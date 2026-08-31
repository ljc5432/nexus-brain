from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAURI = ROOT / "apps" / "desktop" / "src-tauri" / "tauri.conf.json"
CHECKER = ROOT / "scripts" / "check_s11_product_packaging.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_s11_product_packaging", CHECKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_product_packaging_contract() -> None:
    assert _load_checker().validate() == []


def test_tauri_nsis_runtime_resource_and_csp() -> None:
    payload = json.loads(TAURI.read_text(encoding="utf-8"))
    assert payload["bundle"]["targets"] == ["nsis"]
    assert payload["bundle"]["resources"] == {"../../../build/s11/runtime/": "runtime/"}
    assert payload["app"]["security"]["csp"] is not None
    assert payload["bundle"]["windows"]["webviewInstallMode"]["type"] == "downloadBootstrapper"


def test_release_evidence_never_claims_strict_g10_pass() -> None:
    source = (ROOT / "scripts" / "write_s11_release_evidence.py").read_text(encoding="utf-8")
    assert "DEFERRED_RETRIEVAL_QUALITY" in source
