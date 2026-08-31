from __future__ import annotations

import argparse
import gc
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path

TRACKED_TABLES = (
    "workspaces",
    "documents",
    "conversations",
    "memories",
    "research_runs",
    "action_runs",
    "tool_calls",
    "action_approvals",
    "eval_runs",
    "feedback_candidates",
)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def table_counts(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    with closing(sqlite3.connect(path)) as connection:
        existing = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in TRACKED_TABLES:
            if table in existing:
                row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
                assert row is not None
                counts[table] = int(row[0])
    return counts


def consistent_backup(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    source_uri = f"file:{source.as_posix()}?mode=ro"

    with (
        closing(sqlite3.connect(source_uri, uri=True)) as source_connection,
        closing(sqlite3.connect(target)) as target_connection,
    ):
        source_connection.backup(target_connection)


def current_revision(path: Path) -> str | None:
    with closing(sqlite3.connect(path)) as connection:
        revision_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()

    if revision_row is None:
        return None
    return str(revision_row[0])


def wait_json(url: str, timeout_seconds: float = 45.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None

    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as response:
                payload = json.load(response)
            if not isinstance(payload, dict):
                raise RuntimeError(f"Expected JSON object from {url}")
            return payload
        except Exception as exc:
            last_error = exc
            time.sleep(0.25)

    raise RuntimeError(f"Timed out waiting for {url}: {last_error}")


def post(url: str, token: str) -> None:
    request = urllib.request.Request(
        url,
        method="POST",
        headers={"X-Nexus-Runtime-Token": token},
    )
    with urllib.request.urlopen(request, timeout=5.0):
        pass


def cleanup_temp_directory(path: Path, attempts: int = 10) -> None:
    """Remove a Windows temp tree after all SQLite/process handles are closed."""

    last_error: OSError | None = None

    for attempt in range(1, attempts + 1):
        gc.collect()
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            last_error = exc
            if attempt == attempts:
                break
            time.sleep(min(0.25 * attempt, 2.0))

    raise RuntimeError(
        f"Could not clean upgrade snapshot temp directory after {attempts} attempts: "
        f"{path}: {last_error}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Verify S11 migration against a non-destructive SQLite backup of existing AppData."
        )
    )
    parser.add_argument("--source-data-dir", required=True, type=Path)
    parser.add_argument(
        "--runtime-exe",
        type=Path,
        default=Path("build/s11/runtime/python/nexus-runtime.exe"),
    )
    parser.add_argument(
        "--release-metadata",
        type=Path,
        default=Path("release/version.json"),
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=Path("build/s11/evidence/upgrade-snapshot.json"),
    )
    return parser.parse_args()


def verify_upgrade(
    *,
    source_db: Path,
    runtime_exe: Path,
    expected_revision: str,
) -> dict[str, object]:
    before = table_counts(source_db)
    temp_root = Path(tempfile.mkdtemp(prefix="nexus-s11-upgrade-"))

    try:
        target_db = temp_root / "database" / "nexus-brain.db"
        consistent_backup(source_db, target_db)

        port = free_port()
        token = str(uuid.uuid4())
        environment = os.environ.copy()
        environment.update(
            {
                "NEXUS_PROFILE": "prod",
                "NEXUS_API_HOST": "127.0.0.1",
                "NEXUS_API_PORT": str(port),
                "NEXUS_DATA_DIR": str(temp_root),
                "NEXUS_RUNTIME_TOKEN": token,
                "NEXUS_BUILD_COMMIT": "upgrade-snapshot",
                "NEXUS_BUILD_TIME_UTC": "upgrade-snapshot",
            }
        )
        environment.pop("NEXUS_QDRANT_URL", None)

        process = subprocess.Popen(
            [str(runtime_exe), "api"],
            env=environment,
            cwd=runtime_exe.parent,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        try:
            ready = wait_json(f"http://127.0.0.1:{port}/health/ready")
            if ready.get("ready") is not True:
                raise RuntimeError("Packaged API did not become ready against upgrade snapshot")

            post(f"http://127.0.0.1:{port}/runtime/shutdown", token)
            process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

        after = table_counts(target_db)
        for table, before_count in before.items():
            after_count = after.get(table, -1)
            if after_count < before_count:
                raise RuntimeError(
                    f"Upgrade lost rows in {table}: before={before_count}, after={after_count}"
                )

        revision = current_revision(target_db)
        if revision != expected_revision:
            raise RuntimeError(
                f"Upgrade migration head mismatch: expected={expected_revision}, actual={revision}"
            )

        evidence: dict[str, object] = {
            "status": "PASS",
            "kind": "upgrade-snapshot",
            "schema_head": revision,
            "source_database": str(source_db),
            "before_counts": before,
            "after_counts": after,
            "non_destructive_backup": True,
            "temp_cleanup_verified": True,
        }
    finally:
        cleanup_temp_directory(temp_root)

    return evidence


def main() -> int:
    args = parse_args()

    source_db = args.source_data_dir / "database" / "nexus-brain.db"
    if not source_db.is_file():
        raise SystemExit(f"Existing AppData database not found: {source_db}")
    if not args.runtime_exe.is_file():
        raise SystemExit(f"Packaged runtime not found: {args.runtime_exe}")

    release = json.loads(args.release_metadata.read_text(encoding="utf-8"))
    evidence = verify_upgrade(
        source_db=source_db,
        runtime_exe=args.runtime_exe,
        expected_revision=str(release["schema_head"]),
    )

    # Write PASS evidence only after the temporary upgraded database has been
    # successfully closed and removed.
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )

    print("S11 UPGRADE SNAPSHOT VERIFY PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
