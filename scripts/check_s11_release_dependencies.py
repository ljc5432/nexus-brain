from __future__ import annotations

import json
import re
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "requirements" / "base.txt"
LOCK = ROOT / "requirements" / "release-win-py312.lock.txt"
META = ROOT / "requirements" / "release-win-py312.meta.json"

_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]+\])?")
_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)$")
_HEX_PART_RE = re.compile(r"^[0-9a-f]{8}$")
_DEV_ONLY = {"detect-secrets", "mypy", "pre-commit", "pytest", "ruff"}


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def decode_sha256_parts(value: object, field_name: str) -> str:
    if not isinstance(value, list) or len(value) != 8:
        raise ValueError(f"{field_name} must contain exactly eight SHA-256 hex parts")
    parts: list[str] = []
    for part in value:
        if not isinstance(part, str) or _HEX_PART_RE.fullmatch(part) is None:
            raise ValueError(f"{field_name} contains an invalid SHA-256 hex part")
        parts.append(part)
    return "".join(parts)


def direct_requirement_names(path: Path) -> set[str]:
    names: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        match = _NAME_RE.match(line)
        if match is None:
            raise ValueError(f"Unsupported base requirement syntax: {line}")
        names.add(normalize_name(match.group(1)))
    return names


def parse_lock(path: Path) -> dict[str, str]:
    packages: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("-e ", "-r ", "--")) or " @ " in line or line.startswith((".", "/")):
            raise ValueError(f"Release lock contains a non-version-pinned entry: {line}")
        match = _PIN_RE.fullmatch(line)
        if match is None:
            raise ValueError(f"Release lock entry must use exact 'name==version' syntax: {line}")
        name = normalize_name(match.group(1))
        if name in packages:
            raise ValueError(f"Duplicate package in release lock: {name}")
        packages[name] = match.group(2)
    if not packages:
        raise ValueError("Release lock is empty")
    return packages


def validate(base: Path = BASE, lock: Path = LOCK, meta: Path = META) -> list[str]:
    errors: list[str] = []
    if not base.is_file():
        return [f"Missing runtime dependency intent file: {base}"]
    if not lock.is_file():
        return [f"Missing S11 release lock: {lock}"]
    if not meta.is_file():
        return [f"Missing S11 release lock metadata: {meta}"]

    try:
        direct = direct_requirement_names(base)
        packages = parse_lock(lock)
    except ValueError as exc:
        return [str(exc)]

    missing = sorted(direct - packages.keys())
    if missing:
        errors.append("Release lock is missing direct runtime requirements: " + ", ".join(missing))

    leaked_dev = sorted(_DEV_ONLY & packages.keys())
    if leaked_dev:
        errors.append("Release lock contains development-only packages: " + ", ".join(leaked_dev))

    try:
        metadata = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"Invalid release lock metadata: {exc}")
        return errors

    expected_python = metadata.get("python_series")
    if expected_python != "3.12":
        errors.append(
            f"release dependency metadata python_series must be '3.12', got {expected_python!r}"
        )

    expected_platform = metadata.get("platform")
    if expected_platform != "windows-x86_64":
        errors.append(
            "release dependency metadata platform must be 'windows-x86_64', "
            f"got {expected_platform!r}"
        )

    try:
        base_hash = decode_sha256_parts(metadata.get("base_sha256_parts"), "base_sha256_parts")
        lock_hash = decode_sha256_parts(metadata.get("lock_sha256_parts"), "lock_sha256_parts")
    except ValueError as exc:
        errors.append(str(exc))
        return errors

    actual_base_hash = sha256_file(base)
    if base_hash != actual_base_hash:
        errors.append(
            "requirements/base.txt changed after the S11 release lock was generated; "
            "regenerate the release lock"
        )

    actual_lock_hash = sha256_file(lock)
    if lock_hash != actual_lock_hash:
        errors.append(
            "requirements/release-win-py312.lock.txt changed after metadata generation; "
            "regenerate the release lock"
        )

    return errors


def main() -> int:
    errors = validate()
    if errors:
        print("S11 RELEASE DEPENDENCY CHECK FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("S11 RELEASE DEPENDENCY CHECK PASS: Windows x86_64 / Python 3.12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
