from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "apps" / "desktop" / "src-tauri" / "tauri.conf.json"
RELEASE = ROOT / "release" / "version.json"

REQUIRED_SCRIPTS = (
    "scripts/stage_s11_product_runtime.ps1",
    "scripts/build_s11_product_rc.ps1",
    "scripts/verify_s11_staged_runtime.ps1",
    "scripts/verify_s11_upgrade_snapshot.py",
    "scripts/check_s11_artifact_security.ps1",
    "scripts/check_s11_clean_machine.ps1",
    "scripts/write_s11_release_evidence.py",
    "scripts/check_s11_product_closure.ps1",
)


def validate() -> list[str]:
    errors: list[str] = []
    tauri = json.loads(TAURI.read_text(encoding="utf-8"))
    release = json.loads(RELEASE.read_text(encoding="utf-8"))
    if tauri.get("version") != release.get("version"):
        errors.append("Tauri version must match release/version.json")
    bundle = tauri.get("bundle", {})
    if bundle.get("targets") != ["nsis"]:
        errors.append("S11 RC must build the NSIS Windows installer only")
    if bundle.get("resources") != {"../../../build/s11/runtime/": "runtime/"}:
        errors.append("Tauri runtime resource mapping drifted from build/s11/runtime -> runtime/")
    windows = bundle.get("windows", {})
    if windows.get("webviewInstallMode", {}).get("type") != "downloadBootstrapper":
        errors.append("Windows WebView2 install mode must remain downloadBootstrapper")
    install_mode = windows.get("nsis", {}).get("installMode")
    if install_mode in {"perMachine", "both"}:
        errors.append("S11 RC must not require an administrator/system-wide NSIS install")
    csp = tauri.get("app", {}).get("security", {}).get("csp")
    if not isinstance(csp, dict):
        errors.append("Production Tauri CSP must be enabled")
    else:
        default_src = str(csp.get("default-src", ""))
        connect_src = str(csp.get("connect-src", ""))
        script_src = str(csp.get("script-src", ""))
        if "'self'" not in default_src:
            errors.append("CSP default-src must include 'self'")
        if "ipc:" not in connect_src:
            errors.append("CSP connect-src must permit Tauri IPC")
        if "'unsafe-eval'" in script_src:
            errors.append("CSP script-src must not permit unsafe-eval")
    for relative in REQUIRED_SCRIPTS:
        if not (ROOT / relative).is_file():
            errors.append(f"Missing S11 product closure script: {relative}")
    if release.get("channel") != "rc":
        errors.append("S11 packaging closure must remain an RC while Strict G10 is deferred")
    if release.get("version") == "1.0.0":
        errors.append("Do not package the deferred-G10 state as stable v1.0.0")
    return errors


def main() -> int:
    errors = validate()
    if errors:
        print("S11 PRODUCT PACKAGING CHECK FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("S11 PRODUCT PACKAGING CHECK PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
