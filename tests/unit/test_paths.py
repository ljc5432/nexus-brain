from pathlib import Path

from nexus_core.paths import AppPaths


def test_app_paths_use_supplied_root(tmp_path: Path) -> None:
    paths = AppPaths.resolve(tmp_path / "nexus-data")
    paths.ensure()

    assert paths.root == (tmp_path / "nexus-data").resolve()
    assert paths.database_dir.is_dir()
    assert paths.files_dir.is_dir()
    assert paths.artifacts_dir.is_dir()
    assert paths.vector_dir.is_dir()
    assert paths.models_dir.is_dir()
    assert paths.logs_dir.is_dir()
    assert paths.diagnostics_dir.is_dir()
    assert paths.runtime_dir.is_dir()


def test_app_paths_are_derived_from_one_root(tmp_path: Path) -> None:
    paths = AppPaths.resolve(tmp_path / "root")
    for child in (
        paths.config_dir,
        paths.database_dir,
        paths.files_dir,
        paths.artifacts_dir,
        paths.vector_dir,
        paths.models_dir,
        paths.logs_dir,
        paths.diagnostics_dir,
        paths.runtime_dir,
    ):
        assert child.is_relative_to(paths.root)
