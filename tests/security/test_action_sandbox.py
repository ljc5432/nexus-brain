from __future__ import annotations

import os
from pathlib import Path

import pytest
from nexus_core.action.sandbox import WorkspaceSandbox
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths


def test_workspace_sandbox_rejects_traversal_absolute_unc_drive_and_ads(tmp_path: Path) -> None:
    sandbox = WorkspaceSandbox(AppPaths.resolve(tmp_path / "appdata"))

    blocked = [
        "../outside.txt",
        "nested/../../outside.txt",
        "/etc/passwd",
        r"C:\private\outside.txt",
        r"\\server\share\file.txt",
        "safe.txt:secret",
        "CON.txt",
        "report.md.",
    ]
    for value in blocked:
        with pytest.raises(ApiError) as exc_info:
            sandbox.resolve("workspace-a", value)
        assert exc_info.value.code == "WORKSPACE_PATH_DENIED"

    resolved = sandbox.resolve("workspace-a", "reports/final.md", create_parent=True)
    root = sandbox.workspace_root("workspace-a")
    assert resolved.relative_path == "reports/final.md"
    assert resolved.absolute_path.parent.is_dir()
    assert resolved.absolute_path.is_relative_to(root)


def test_workspace_sandbox_rejects_symlink_escape_when_supported(tmp_path: Path) -> None:
    sandbox = WorkspaceSandbox(AppPaths.resolve(tmp_path / "appdata"))
    root = sandbox.workspace_root("workspace-a")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "escape"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable in this environment")

    with pytest.raises(ApiError) as exc_info:
        sandbox.resolve("workspace-a", "escape/secret.md")
    assert exc_info.value.code == "WORKSPACE_PATH_DENIED"
