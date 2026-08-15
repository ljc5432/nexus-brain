from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# Generated caches and downloaded runtime binaries are not source/configuration. Scanning them
# creates noisy false positives and can make the security check unnecessarily slow.
#
# detect-secrets 1.5.0 already treats several generated lockfiles (package-lock.json,
# yarn.lock, Cargo.lock, etc.) as non-source files, but that release does not include
# pnpm-lock.yaml in its built-in lockfile heuristic. We therefore exclude pnpm-lock.yaml
# from the entropy scan and perform a narrow credential sanity check on it below.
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
)

# pnpm-lock.yaml contains many SRI values such as sha512-<base64>. Those values are expected
# to look like high-entropy secrets, so feeding the generated lockfile to an entropy detector
# produces a large number of false positives. We still protect the lockfile against the two
# credential shapes that should never be committed there: secret-like YAML fields and URLs
# containing embedded user credentials.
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


def _check_pnpm_lock() -> list[str]:
    """Return safe-to-print descriptions of suspicious pnpm lockfile lines.

    We deliberately report only the line number and finding type, never the line contents,
    because the line itself could contain a real credential.
    """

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


def main() -> int:
    lockfile_findings = _check_pnpm_lock()
    if lockfile_findings:
        print("Secret scan FAILED. Suspicious generated-lockfile content:", file=sys.stderr)
        for finding in lockfile_findings:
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
