from __future__ import annotations

import importlib.util
from pathlib import Path

from nexus_core.config import get_settings


def test_prod_settings_ignore_current_directory_dotenv(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / ".env").write_text("NEXUS_API_PORT=54321\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NEXUS_PROFILE", "prod")
    monkeypatch.delenv("NEXUS_API_PORT", raising=False)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.profile == "prod"
        assert settings.api_port == 0
    finally:
        get_settings.cache_clear()


def test_prod_settings_still_read_explicit_environment(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_PROFILE", "prod")
    monkeypatch.setenv("NEXUS_API_PORT", "54322")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.profile == "prod"
        assert settings.api_port == 54322
    finally:
        get_settings.cache_clear()


def test_packaged_runtime_entry_is_importable() -> None:
    root = Path(__file__).resolve().parents[2]
    entry = root / "packaging" / "sidecars" / "runtime_entry.py"
    spec = importlib.util.spec_from_file_location("nexus_runtime_entry", entry)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.main)
