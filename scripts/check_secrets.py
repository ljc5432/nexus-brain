from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# Generated caches, runtime binaries, package-manager integrity data, and signed/hash-based
# release evidence are not source/configuration inputs for entropy scanning. Files excluded
# here receive narrow fail-closed validation below where appropriate.
_EXCLUDED_PATHS = (
    r"(^|[\\/])(?:"
    r"\.git|"
    r"\.venv|"
    r"\.mypy_cache|"
    r"\.ruff_cache|"
    r"\.pytest_cache|"
    r"__pycache__|"
    r"node_modules|"
    r"target|"
    r"dist|"
    r"build|"
    r"vendor"
    r")(?:[\\/]|$)"
    r"|(^|[\\/])pnpm-lock\.yaml$"
    r"|(^|[\\/])clean-machine-[^\\/]+\.json$"
)

_LOCKFILE_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "credential-like YAML field",
        re.compile(
            r"^\s*(?:_auth|_authToken|authToken|password|passwd|secret|api[_-]?key|"
            r"access[_-]?token)\s*:\s*\S+",
            re.IGNORECASE,
        ),
    ),
    (
        "URL with embedded credentials",
        re.compile(r"https?://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE),
    ),
)

_SUSPICIOUS_JSON_KEY = re.compile(
    r"(?:^|[_-])(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|_auth)(?:$|[_-])",
    re.IGNORECASE,
)
_URL_WITH_CREDENTIALS = re.compile(r"https?://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_GIT_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _check_pnpm_lock() -> list[str]:
    lockfile = ROOT / "pnpm-lock.yaml"
    if not lockfile.is_file():
        return []

    findings: list[str] = []
    for line_number, line in enumerate(
        lockfile.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        for description, pattern in _LOCKFILE_CREDENTIAL_PATTERNS:
            if pattern.search(line):
                findings.append(f"pnpm-lock.yaml:{line_number}: {description}")
    return findings


def _walk_json(value: Any, path: str = "$") -> list[str]:
    findings: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}"
            if _SUSPICIOUS_JSON_KEY.search(key_text):
                findings.append(f"{child_path}: credential-like field name")
            findings.extend(_walk_json(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            findings.extend(_walk_json(child, f"{path}[{index}]"))
    elif isinstance(value, str) and _URL_WITH_CREDENTIALS.search(value):
        findings.append(f"{path}: URL with embedded credentials")
    return findings


def _check_clean_machine_evidence() -> list[str]:
    """Validate hash-heavy S11 clean-machine evidence without entropy false positives."""

    findings: list[str] = []
    for evidence_path in sorted(ROOT.glob("clean-machine-*.json")):
        try:
            payload = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            findings.append(f"{evidence_path.name}: invalid/unreadable JSON")
            continue

        if not isinstance(payload, dict):
            findings.append(f"{evidence_path.name}: root must be a JSON object")
            continue

        findings.extend(f"{evidence_path.name}:{item}" for item in _walk_json(payload))

        installer_sha256 = payload.get("installer_sha256")
        if not isinstance(installer_sha256, str) or not _SHA256_RE.fullmatch(installer_sha256):
            findings.append(
                f"{evidence_path.name}: installer_sha256 must be exactly 64 hex characters"
            )

        git_commit = payload.get("git_commit")
        if not isinstance(git_commit, str) or not _GIT_COMMIT_RE.fullmatch(git_commit):
            findings.append(f"{evidence_path.name}: git_commit must be exactly 40 hex characters")

    return findings


def main() -> int:
    narrow_findings = _check_pnpm_lock() + _check_clean_machine_evidence()
    if narrow_findings:
        print("Secret scan FAILED. Suspicious excluded-file content:", file=sys.stderr)
        for finding in narrow_findings:
            print(f"  - {finding}", file=sys.stderr)
        print("Never whitelist a real secret.", file=sys.stderr)
        return 1

    command = [
        sys.executable,
        "-m",
        "detect_secrets",
        "scan",
        "--all-files",
        "--exclude-files",
        _EXCLUDED_PATHS,
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )
    if completed.returncode != 0:
        print(completed.stderr or completed.stdout, file=sys.stderr)
        return completed.returncode

    report: dict[str, Any] = json.loads(completed.stdout)
    results: dict[str, list[dict[str, Any]]] = report.get("results", {})
    findings = {path: items for path, items in results.items() if items}
    if findings:
        print(json.dumps(findings, indent=2), file=sys.stderr)
        print("Secret scan FAILED. Never whitelist a real secret.", file=sys.stderr)
        return 1

    print("Secret scan PASS: no findings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
