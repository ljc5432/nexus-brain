from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nexus_core.observability.retention import cleanup_observability_storage


def _write_with_mtime(path: Path, *, content: bytes, modified_at: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    timestamp = modified_at.timestamp()
    os.utime(path, (timestamp, timestamp))


def test_cleanup_prunes_stale_rotated_logs_and_diagnostic_exports(tmp_path: Path) -> None:
    now = datetime(2026, 8, 28, 12, 0, tzinfo=UTC)
    logs_dir = tmp_path / "logs"
    diagnostics_dir = tmp_path / "diagnostics"

    active_log = logs_dir / "api.jsonl"
    stale_rotated = logs_dir / "api.jsonl.1"
    fresh_rotated = logs_dir / "worker.jsonl.1"
    _write_with_mtime(
        active_log,
        content=b"active",
        modified_at=now - timedelta(days=30),
    )
    _write_with_mtime(
        stale_rotated,
        content=b"stale-log",
        modified_at=now - timedelta(days=8),
    )
    _write_with_mtime(
        fresh_rotated,
        content=b"fresh-log",
        modified_at=now - timedelta(days=1),
    )

    exports: list[Path] = []
    for index, age_days in enumerate((1, 2, 3, 9), start=1):
        export = diagnostics_dir / f"nexus-diagnostics-2026082{index}T120000Z.zip"
        _write_with_mtime(
            export,
            content=(f"export-{index}".encode()),
            modified_at=now - timedelta(days=age_days),
        )
        exports.append(export)

    report = cleanup_observability_storage(
        logs_dir=logs_dir,
        diagnostics_dir=diagnostics_dir,
        log_retention_days=7,
        diagnostics_retention_days=7,
        diagnostics_max_exports=2,
        now=now,
    )

    assert active_log.exists()
    assert not stale_rotated.exists()
    assert fresh_rotated.exists()
    assert exports[0].exists()
    assert exports[1].exists()
    assert not exports[2].exists()
    assert not exports[3].exists()
    assert report.removed_log_files == 1
    assert report.removed_diagnostic_exports == 2
    assert report.reclaimed_bytes > 0
