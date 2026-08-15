from pathlib import Path

from nexus_core.config import Settings


def test_settings_accept_dynamic_port(tmp_path: Path) -> None:
    settings = Settings(profile="test", api_port=0, data_dir=tmp_path)
    assert settings.api_port == 0
    assert settings.app_paths().root == tmp_path.resolve()
