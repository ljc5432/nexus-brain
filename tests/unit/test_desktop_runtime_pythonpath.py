from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUPERVISOR = ROOT / "apps" / "desktop" / "src-tauri" / "src" / "runtime" / "supervisor.rs"


def test_desktop_runtime_pythonpath_includes_agent_runtime() -> None:
    source = SUPERVISOR.read_text(encoding="utf-8")
    assert 'project_root.join("packages/agent_runtime/src").display()' in source
