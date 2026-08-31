# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path.cwd()
SOURCE_PATHS = [
    ROOT / "apps" / "api" / "src",
    ROOT / "apps" / "worker" / "src",
    ROOT / "packages" / "core" / "src",
    ROOT / "packages" / "agent_runtime" / "src",
]
for source_path in reversed(SOURCE_PATHS):
    sys.path.insert(0, str(source_path))


def collect_optional(package: str):
    if importlib.util.find_spec(package) is None:
        return [], [], []
    datas, binaries, hiddenimports = collect_all(package)
    try:
        datas += copy_metadata(package, recursive=True)
    except Exception:
        pass
    return datas, binaries, hiddenimports


datas = [
    (
        str(ROOT / "packages" / "core" / "src" / "nexus_core" / "storage" / "migrations"),
        "nexus_core/storage/migrations",
    ),
]
binaries = []
hiddenimports = []

# Docling and its companion modules use dynamic imports and package resources. Collect them
# explicitly so PDF/document support survives the frozen runtime instead of only passing a
# lightweight API startup smoke.
for package in (
    "docling",
    "docling_core",
    "docling_parse",
    "docling_ibm_models",
    "keyring",
    "win32ctypes",
):
    package_datas, package_binaries, package_hiddenimports = collect_optional(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

# keyring discovers operating-system backends through entry points/dynamic imports.
# Keep the Windows backend explicit so a frozen build cannot silently lose
# Windows Credential Manager support.
hiddenimports += [
    "keyring.backends.Windows",
    "win32ctypes.pywin32.pywintypes",
    "win32ctypes.pywin32.win32cred",
]

analysis = Analysis(
    [str(ROOT / "packaging" / "sidecars" / "runtime_entry.py")],
    pathex=[str(path) for path in SOURCE_PATHS],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["detect_secrets", "mypy", "pre_commit", "pytest", "ruff"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="nexus-runtime",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
collect = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="python",
)
