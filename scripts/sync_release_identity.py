from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
METADATA_PATH = ROOT / "release" / "version.json"
PYTHON_TARGET = ROOT / "packages" / "core" / "src" / "nexus_core" / "release_identity.py"
TAURI_CONFIG = ROOT / "apps" / "desktop" / "src-tauri" / "tauri.conf.json"
CARGO_TOML = ROOT / "apps" / "desktop" / "src-tauri" / "Cargo.toml"
CARGO_LOCK = ROOT / "apps" / "desktop" / "src-tauri" / "Cargo.lock"
DESKTOP_PACKAGE = ROOT / "apps" / "desktop" / "package.json"
WEB_PACKAGE = ROOT / "apps" / "web" / "package.json"

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
ALLOWED_CHANNELS = {"dev", "alpha", "beta", "rc", "stable"}


@dataclass(frozen=True, slots=True)
class ReleaseMetadata:
    product_name: str
    version: str
    channel: str
    schema_head: str
    qdrant_version: str
    retrieval_contract: str
    g10_dataset_id: str
    g10_dataset_version: str

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> ReleaseMetadata:
        required = {
            "product_name",
            "version",
            "channel",
            "schema_head",
            "qdrant_version",
            "retrieval_contract",
            "g10_dataset_id",
            "g10_dataset_version",
        }
        missing = sorted(required.difference(payload))
        if missing:
            raise ValueError(f"release metadata is missing required keys: {', '.join(missing)}")

        values = {key: str(payload[key]).strip() for key in required}
        empty = sorted(key for key, value in values.items() if not value)
        if empty:
            raise ValueError(f"release metadata contains empty values: {', '.join(empty)}")
        if SEMVER_RE.fullmatch(values["version"]) is None:
            raise ValueError(f"invalid semantic version: {values['version']}")
        if values["channel"] not in ALLOWED_CHANNELS:
            allowed = ", ".join(sorted(ALLOWED_CHANNELS))
            raise ValueError(
                f"invalid release channel {values['channel']!r}; expected one of {allowed}"
            )
        if values["channel"] == "stable" and "-" in values["version"]:
            raise ValueError("stable releases must not use a prerelease semantic version")
        if values["channel"] != "stable" and "-" not in values["version"]:
            raise ValueError("non-stable releases must use a prerelease semantic version")
        return cls(**values)


def load_metadata() -> ReleaseMetadata:
    payload = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("release metadata root must be a JSON object")
    return ReleaseMetadata.from_json(payload)


def render_python(metadata: ReleaseMetadata) -> str:
    return f'''"""Generated release identity. Do not edit directly.

Source of truth: release/version.json
Regenerate with: python scripts/sync_release_identity.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass

PRODUCT_NAME = {json.dumps(metadata.product_name)}
PRODUCT_VERSION = {json.dumps(metadata.version)}
RELEASE_CHANNEL = {json.dumps(metadata.channel)}
SCHEMA_HEAD = {json.dumps(metadata.schema_head)}
QDRANT_VERSION = {json.dumps(metadata.qdrant_version)}
RETRIEVAL_CONTRACT = {json.dumps(metadata.retrieval_contract)}
G10_DATASET_ID = {json.dumps(metadata.g10_dataset_id)}
G10_DATASET_VERSION = {json.dumps(metadata.g10_dataset_version)}


@dataclass(frozen=True, slots=True)
class ReleaseIdentity:
    product_name: str
    version: str
    channel: str
    schema_head: str
    qdrant_version: str
    retrieval_contract: str
    g10_dataset_id: str
    g10_dataset_version: str
    git_commit: str
    build_time_utc: str


def current_release_identity() -> ReleaseIdentity:
    return ReleaseIdentity(
        product_name=PRODUCT_NAME,
        version=PRODUCT_VERSION,
        channel=RELEASE_CHANNEL,
        schema_head=SCHEMA_HEAD,
        qdrant_version=QDRANT_VERSION,
        retrieval_contract=RETRIEVAL_CONTRACT,
        g10_dataset_id=G10_DATASET_ID,
        g10_dataset_version=G10_DATASET_VERSION,
        git_commit=_build_value("NEXUS_BUILD_COMMIT"),
        build_time_utc=_build_value("NEXUS_BUILD_TIME_UTC"),
    )


def release_identity_payload() -> dict[str, str]:
    identity = current_release_identity()
    return {{
        "product_name": identity.product_name,
        "version": identity.version,
        "channel": identity.channel,
        "schema_head": identity.schema_head,
        "qdrant_version": identity.qdrant_version,
        "retrieval_contract": identity.retrieval_contract,
        "g10_dataset_id": identity.g10_dataset_id,
        "g10_dataset_version": identity.g10_dataset_version,
        "git_commit": identity.git_commit,
        "build_time_utc": identity.build_time_utc,
    }}


def _build_value(name: str) -> str:
    return os.environ.get(name, "dev").strip() or "dev"
'''


def read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} root must be a JSON object")
    return payload


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def sync_json_version(path: Path, version: str, *, check: bool) -> bool:
    payload = read_json(path)
    current = payload.get("version")
    if current == version:
        return True
    if check:
        print(f"DRIFT: {path.relative_to(ROOT)} version={current!r}, expected {version!r}")
        return False
    payload["version"] = version
    write_json(path, payload)
    print(f"UPDATED: {path.relative_to(ROOT)} -> {version}")
    return True


def package_section_version(text: str) -> str:
    match = re.search(r"(?ms)^\[package\]\s*.*?^version\s*=\s*\"([^\"]+)\"", text)
    if match is None:
        raise ValueError("Cargo.toml [package] version was not found")
    return match.group(1)


def sync_cargo_toml(version: str, *, check: bool) -> bool:
    text = CARGO_TOML.read_text(encoding="utf-8")
    current = package_section_version(text)
    if current == version:
        return True
    if check:
        print(f"DRIFT: {CARGO_TOML.relative_to(ROOT)} version={current!r}, expected {version!r}")
        return False
    updated, count = re.subn(
        r"(?ms)(^\[package\]\s*.*?^version\s*=\s*)\"[^\"]+\"",
        rf'\g<1>"{version}"',
        text,
        count=1,
    )
    if count != 1:
        raise ValueError("failed to update Cargo.toml [package] version")
    CARGO_TOML.write_text(updated, encoding="utf-8")
    print(f"UPDATED: {CARGO_TOML.relative_to(ROOT)} -> {version}")
    return True


def cargo_lock_version() -> str:
    payload = tomllib.loads(CARGO_LOCK.read_text(encoding="utf-8"))
    packages = payload.get("package", [])
    for package in packages:
        if isinstance(package, dict) and package.get("name") == "nexus-brain":
            return str(package.get("version", ""))
    raise ValueError("nexus-brain package was not found in Cargo.lock")


def check_cargo_lock(version: str) -> bool:
    current = cargo_lock_version()
    if current == version:
        return True
    print(
        f"DRIFT: {CARGO_LOCK.relative_to(ROOT)} nexus-brain version={current!r}, "
        f"expected {version!r}. Run cargo check after syncing release metadata."
    )
    return False


def sync_python(metadata: ReleaseMetadata, *, check: bool) -> bool:
    expected = render_python(metadata)
    current = PYTHON_TARGET.read_text(encoding="utf-8") if PYTHON_TARGET.exists() else ""
    if current == expected:
        return True
    if check:
        print(
            f"DRIFT: {PYTHON_TARGET.relative_to(ROOT)} is not generated from release/version.json"
        )
        return False
    PYTHON_TARGET.write_text(expected, encoding="utf-8", newline="\n")
    print(f"UPDATED: {PYTHON_TARGET.relative_to(ROOT)}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Synchronize Nexus Brain release identity.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail if any release-managed version metadata has drifted",
    )
    args = parser.parse_args()

    try:
        metadata = load_metadata()
        checks = [
            sync_python(metadata, check=args.check),
            sync_json_version(TAURI_CONFIG, metadata.version, check=args.check),
            sync_json_version(DESKTOP_PACKAGE, metadata.version, check=args.check),
            sync_json_version(WEB_PACKAGE, metadata.version, check=args.check),
            sync_cargo_toml(metadata.version, check=args.check),
        ]
        if args.check:
            checks.append(check_cargo_lock(metadata.version))
    except (OSError, ValueError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        print(f"RELEASE IDENTITY ERROR: {exc}", file=sys.stderr)
        return 2

    if not all(checks):
        print("RELEASE IDENTITY CHECK FAILED", file=sys.stderr)
        return 1

    action = "CHECK PASS" if args.check else "SYNC COMPLETE"
    print(f"RELEASE IDENTITY {action}: {metadata.version} ({metadata.channel})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
