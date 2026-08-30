from __future__ import annotations

import importlib.util
import json
from hashlib import sha256
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_s11_release_dependencies.py"
SPEC = importlib.util.spec_from_file_location("check_s11_release_dependencies", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _hash(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _parts(digest: str) -> list[str]:
    return [digest[index : index + 8] for index in range(0, len(digest), 8)]


def _write_meta(base: Path, lock: Path, meta: Path) -> None:
    meta.write_text(
        json.dumps(
            {
                "platform": "windows-x86_64",
                "python_series": "3.12",
                "python_version": "3.12.3",
                "pip_version": "24.0",
                "source": "requirements/base.txt",
                "base_sha256_parts": _parts(_hash(base)),
                "lock_sha256_parts": _parts(_hash(lock)),
            }
        ),
        encoding="utf-8",
    )


def test_release_lock_accepts_exact_runtime_only_snapshot(tmp_path: Path) -> None:
    base = tmp_path / "base.txt"
    lock = tmp_path / "lock.txt"
    meta = tmp_path / "meta.json"
    base.write_text("fastapi>=0.115,<1\ndocling==2.123.0\n", encoding="utf-8")
    lock.write_text("docling==2.123.0\nfastapi==0.141.1\nstarlette==1.6.0\n", encoding="utf-8")
    _write_meta(base, lock, meta)

    assert MODULE.validate(base, lock, meta) == []


def test_release_lock_rejects_dev_dependency_leak(tmp_path: Path) -> None:
    base = tmp_path / "base.txt"
    lock = tmp_path / "lock.txt"
    meta = tmp_path / "meta.json"
    base.write_text("fastapi>=0.115,<1\n", encoding="utf-8")
    lock.write_text("fastapi==0.141.1\npytest==9.1.1\n", encoding="utf-8")
    _write_meta(base, lock, meta)

    errors = MODULE.validate(base, lock, meta)
    assert any("development-only" in error for error in errors)


def test_release_lock_detects_base_drift(tmp_path: Path) -> None:
    base = tmp_path / "base.txt"
    lock = tmp_path / "lock.txt"
    meta = tmp_path / "meta.json"
    base.write_text("fastapi>=0.115,<1\n", encoding="utf-8")
    lock.write_text("fastapi==0.141.1\n", encoding="utf-8")
    _write_meta(base, lock, meta)
    base.write_text("fastapi>=0.115,<1\nhttpx>=0.28,<1\n", encoding="utf-8")

    errors = MODULE.validate(base, lock, meta)
    assert any("base.txt changed" in error for error in errors)


def test_release_lock_rejects_invalid_hash_parts(tmp_path: Path) -> None:
    base = tmp_path / "base.txt"
    lock = tmp_path / "lock.txt"
    meta = tmp_path / "meta.json"
    base.write_text("fastapi>=0.115,<1\n", encoding="utf-8")
    lock.write_text("fastapi==0.141.1\n", encoding="utf-8")
    _write_meta(base, lock, meta)

    metadata = json.loads(meta.read_text(encoding="utf-8"))
    metadata["base_sha256_parts"] = ["not-a-hash"]
    meta.write_text(json.dumps(metadata), encoding="utf-8")

    errors = MODULE.validate(base, lock, meta)
    assert any("exactly eight SHA-256 hex parts" in error for error in errors)
