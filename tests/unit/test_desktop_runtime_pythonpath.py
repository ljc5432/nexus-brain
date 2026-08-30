from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAYOUT = ROOT / "apps" / "desktop" / "src-tauri" / "src" / "runtime" / "layout.rs"


def test_desktop_development_runtime_pythonpath_includes_all_python_sources() -> None:
    source = LAYOUT.read_text(encoding="utf-8")

    expected_paths = (
        'self.root.join("apps/api/src").display()',
        'self.root.join("apps/worker/src").display()',
        'self.root.join("packages/core/src").display()',
        'self.root.join("packages/agent_runtime/src").display()',
    )
    for expected in expected_paths:
        assert expected in source


def test_desktop_runtime_layout_has_distinct_dev_and_packaged_profiles() -> None:
    source = LAYOUT.read_text(encoding="utf-8")

    assert 'RuntimeMode::Development => "dev".into()' in source
    assert 'RuntimeMode::Packaged => "prod".into()' in source
    assert "if self.mode == RuntimeMode::Development" in source
    assert '"PYTHONPATH".into()' in source
