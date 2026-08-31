from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_evidence(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None

    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError(f"Evidence root must be an object: {path}")
    return payload


def pass_state(payload: dict[str, Any] | None) -> str:
    if payload is not None and payload.get("status") == "PASS":
        return "PASS"
    return "PENDING"


def validate_artifact_binding(
    *,
    installer_hash: str,
    release_version: str,
    build: dict[str, Any] | None,
    clean: dict[str, Any] | None,
) -> None:
    if build is not None:
        build_hash = str(build.get("installer_sha256", "")).lower()
        if build_hash != installer_hash:
            raise RuntimeError(
                "Product-build evidence is not bound to the current installer: "
                f"expected={installer_hash}, actual={build_hash or 'missing'}"
            )

        build_version = str(build.get("product_version", ""))
        if build_version != release_version:
            raise RuntimeError(
                "Product-build evidence version mismatch: "
                f"expected={release_version}, actual={build_version or 'missing'}"
            )

    if clean is not None:
        clean_hash = str(clean.get("installer_sha256", "")).lower()
        if clean_hash != installer_hash:
            raise RuntimeError(
                "Clean-machine evidence belongs to a different installer: "
                f"expected={installer_hash}, actual={clean_hash or 'missing'}"
            )

        clean_version = str(clean.get("product_version", ""))
        if clean_version != release_version:
            raise RuntimeError(
                "Clean-machine evidence version mismatch: "
                f"expected={release_version}, actual={clean_version or 'missing'}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Write Nexus Brain S11 RC release evidence.")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--require-final-evidence", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    release = json.loads((root / "release/version.json").read_text(encoding="utf-8"))
    evidence_root = root / "build/s11/evidence"
    artifact_root = root / "build/s11/artifacts"
    installer = artifact_root / (f"Nexus-Brain-Setup-{release['version']}-x64.exe")

    if not installer.is_file():
        raise SystemExit(f"Installer missing: {installer}")

    build = read_evidence(evidence_root / "product-build.json")
    staged = read_evidence(evidence_root / "staged-runtime.json")
    upgrade = read_evidence(evidence_root / "upgrade-snapshot.json")
    clean = read_evidence(evidence_root / "clean-machine.json")

    installer_hash = sha256_file(installer)
    validate_artifact_binding(
        installer_hash=installer_hash,
        release_version=str(release["version"]),
        build=build,
        clean=clean,
    )

    automated = pass_state(build) == "PASS" and pass_state(staged) == "PASS"
    final = automated and pass_state(upgrade) == "PASS" and pass_state(clean) == "PASS"

    if args.require_final_evidence and not final:
        raise SystemExit(
            "Final G11 evidence is incomplete: "
            f"build={pass_state(build)}, "
            f"staged={pass_state(staged)}, "
            f"upgrade={pass_state(upgrade)}, "
            f"clean-machine={pass_state(clean)}"
        )

    manifest: dict[str, Any] = {
        "product_name": release["product_name"],
        "product_version": release["version"],
        "release_channel": release["channel"],
        "schema_head": release["schema_head"],
        "qdrant_version": release["qdrant_version"],
        "retrieval_contract": release["retrieval_contract"],
        "g10_dataset_id": release["g10_dataset_id"],
        "g10_dataset_version": release["g10_dataset_version"],
        "installer": installer.name,
        "installer_sha256": installer_hash,
        "automated_rc_build": "PASS" if automated else "PENDING",
        "upgrade_snapshot": pass_state(upgrade),
        "clean_machine_g11": pass_state(clean),
        "g11_rc": "PASS" if final else "PENDING",
        "strict_g10": "DEFERRED_RETRIEVAL_QUALITY",
    }

    if build:
        manifest["git_commit"] = build.get("git_commit")
        manifest["build_time_utc"] = build.get("build_time_utc")

    artifact_root.mkdir(parents=True, exist_ok=True)
    (artifact_root / "release-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    (artifact_root / "SHA256SUMS.txt").write_text(
        f"{installer_hash}  {installer.name}\n",
        encoding="ascii",
    )

    report_lines = [
        "# Nexus Brain S11 G11 RC Report",
        "",
        f"- Product: {release['product_name']} {release['version']}",
        f"- Installer SHA-256: `{installer_hash}`",
        "",
        "## G11 evidence",
        "",
        "| Gate | Status |",
        "| --- | --- |",
        f"| Product build / NSIS installer | {pass_state(build)} |",
        f"| Staged API + Worker + Qdrant | {pass_state(staged)} |",
        f"| Existing-AppData upgrade snapshot | {pass_state(upgrade)} |",
        f"| Exact-installer clean-machine smoke | {pass_state(clean)} |",
        f"| G11 RC | {'PASS' if final else 'PENDING'} |",
        "",
        "Strict G10 remains deferred only on `RETRIEVAL-G10-DEBT-01`.",
        "Stable `v1.0.0` remains forbidden until Strict G10 and final G11 pass.",
        "",
    ]
    (artifact_root / "G11_REPORT.md").write_text(
        "\n".join(report_lines),
        encoding="utf-8",
    )

    if final:
        print("S11 RELEASE EVIDENCE FINAL PASS")
    else:
        print("S11 RELEASE EVIDENCE WRITTEN (final evidence pending)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
