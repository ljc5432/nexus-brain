from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

DEFAULT_LOG_RETENTION_DAYS = 7
DEFAULT_DIAGNOSTICS_RETENTION_DAYS = 7
DEFAULT_DIAGNOSTICS_MAX_EXPORTS = 10
DEFAULT_CLEANUP_INTERVAL_SECONDS = 6 * 60 * 60


@dataclass(frozen=True, slots=True)
class CleanupReport:
    removed_log_files: int = 0
    removed_diagnostic_exports: int = 0
    reclaimed_bytes: int = 0


def cleanup_observability_storage(
    *,
    logs_dir: Path,
    diagnostics_dir: Path,
    log_retention_days: int = DEFAULT_LOG_RETENTION_DAYS,
    diagnostics_retention_days: int = DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
    diagnostics_max_exports: int = DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
    now: datetime | None = None,
) -> CleanupReport:
    """Prune stale operational files without touching active structured logs.

    ``RotatingFileHandler`` already bounds the active API/worker logs by size. This cleanup adds an
    age-based safety net for rotated ``*.jsonl.N`` files and keeps diagnostic ZIP exports bounded by
    both age and count. Active ``*.jsonl`` files are intentionally never deleted here because they
    may be open by a running process, especially on Windows.
    """

    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)

    removed_logs, log_bytes = _cleanup_rotated_logs(
        logs_dir=logs_dir,
        cutoff=current - timedelta(days=log_retention_days),
    )
    removed_exports, export_bytes = cleanup_diagnostic_exports(
        diagnostics_dir=diagnostics_dir,
        retention_days=diagnostics_retention_days,
        max_exports=diagnostics_max_exports,
        now=current,
    )
    return CleanupReport(
        removed_log_files=removed_logs,
        removed_diagnostic_exports=removed_exports,
        reclaimed_bytes=log_bytes + export_bytes,
    )


def cleanup_diagnostic_exports(
    *,
    diagnostics_dir: Path,
    retention_days: int = DEFAULT_DIAGNOSTICS_RETENTION_DAYS,
    max_exports: int = DEFAULT_DIAGNOSTICS_MAX_EXPORTS,
    now: datetime | None = None,
) -> tuple[int, int]:
    diagnostics_dir.mkdir(parents=True, exist_ok=True)
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    cutoff_timestamp = (current - timedelta(days=retention_days)).timestamp()

    exports = sorted(
        diagnostics_dir.glob("nexus-diagnostics-*.zip"),
        key=_safe_mtime,
        reverse=True,
    )
    overflow = set(exports[max_exports:]) if max_exports >= 0 else set()

    removed = 0
    reclaimed = 0
    for path in exports:
        is_stale = _safe_mtime(path) < cutoff_timestamp
        if not is_stale and path not in overflow:
            continue
        deleted, size = _unlink_file(path)
        removed += int(deleted)
        reclaimed += size
    return removed, reclaimed


def _cleanup_rotated_logs(*, logs_dir: Path, cutoff: datetime) -> tuple[int, int]:
    if not logs_dir.exists():
        return 0, 0

    cutoff_timestamp = cutoff.timestamp()
    removed = 0
    reclaimed = 0
    for path in logs_dir.glob("*.jsonl.*"):
        if not path.is_file() or _safe_mtime(path) >= cutoff_timestamp:
            continue
        deleted, size = _unlink_file(path)
        removed += int(deleted)
        reclaimed += size
    return removed, reclaimed


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return float("inf")


def _unlink_file(path: Path) -> tuple[bool, int]:
    try:
        size = path.stat().st_size
        path.unlink()
    except OSError:
        return False, 0
    return True, size
