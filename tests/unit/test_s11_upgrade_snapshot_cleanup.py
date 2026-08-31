from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_s11_upgrade_snapshot.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("verify_s11_upgrade_snapshot", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sqlite_helpers_release_file_handles_before_cleanup(tmp_path: Path) -> None:
    module = _load_module()

    source = tmp_path / "source.db"
    target = tmp_path / "copy" / "target.db"

    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY)")
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO workspaces (id) VALUES ('workspace-a')")
        connection.execute("INSERT INTO alembic_version (version_num) VALUES ('20260830_0015')")

    module.consistent_backup(source, target)

    assert module.table_counts(target)["workspaces"] == 1
    assert module.current_revision(target) == "20260830_0015"

    target.unlink()
    assert not target.exists()


def test_upgrade_script_writes_evidence_only_after_cleanup_contract() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "closing(sqlite3.connect" in source
    assert "cleanup_temp_directory(temp_root)" in source
    assert "temp_cleanup_verified" in source
    assert "Write PASS evidence only after" in source
