from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_PARTS = {
    "node_modules",
    "__pycache__",
    ".venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    "dist",
    "build",
}
FORBIDDEN_SUFFIXES = {
    ".db",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".pyo",
    ".wal",
    ".shm",
}
FORBIDDEN_NAMES = {".env"}


def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        check=False,
        text=True,
    )


def tracked_files() -> list[Path]:
    repo_check = _run_git("rev-parse", "--show-toplevel")
    if repo_check.returncode != 0:
        message = (repo_check.stderr or repo_check.stdout).strip()
        raise RuntimeError(
            "Repository hygiene requires a valid Git working tree.\n"
            f"Expected root: {ROOT}\n"
            f"Git says: {message}"
        )

    completed = _run_git("ls-files")
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"`git ls-files` failed:\n{message}")

    return [Path(line.strip()) for line in completed.stdout.splitlines() if line.strip()]


def main() -> int:
    try:
        tracked = tracked_files()
    except RuntimeError as exc:
        print(f"Repository hygiene ERROR:\n{exc}", file=sys.stderr)
        return 2

    failures: list[str] = []
    for relative in tracked:
        if any(part in FORBIDDEN_PARTS for part in relative.parts):
            failures.append(f"forbidden directory: {relative}")
        if relative.name in FORBIDDEN_NAMES:
            failures.append(f"forbidden tracked file: {relative}")
        if relative.suffix.lower() in FORBIDDEN_SUFFIXES:
            failures.append(f"forbidden generated/data file: {relative}")

        # The S1 Qdrant executable is a development dependency downloaded by the bootstrap
        # script. Source control only keeps vendor/qdrant/.gitkeep; S11 owns release bundling.
        parts_lower = [part.lower() for part in relative.parts]
        if (
            len(parts_lower) >= 2
            and parts_lower[:2] == ["vendor", "qdrant"]
            and relative.name != ".gitkeep"
        ):
            failures.append(f"forbidden downloaded runtime binary/artifact: {relative}")

    if failures:
        print("Repository hygiene FAILED:", file=sys.stderr)
        for failure in failures:
            print(f" - {failure}", file=sys.stderr)
        return 1

    print(f"Repository hygiene PASS. Checked {len(tracked)} tracked/staged files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
