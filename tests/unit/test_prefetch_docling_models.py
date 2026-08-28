from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType


def _load_script() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "prefetch_docling_models.py"
    spec = importlib.util.spec_from_file_location("prefetch_docling_models", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys_modules_before = dict(__import__("sys").modules)
    __import__("sys").modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        for key in set(__import__("sys").modules) - set(sys_modules_before):
            if key == spec.name:
                continue
        __import__("sys").modules.pop(spec.name, None)
    return module


def test_explicit_proxy_normalizes_mixed_port() -> None:
    script = _load_script()
    proxy = script._parse_explicit_proxy("127.0.0.1:7897")

    assert proxy.huggingface_url == "socks5://127.0.0.1:7897"
    assert proxy.requests_url == "http://127.0.0.1:7897"


def test_explicit_proxy_takes_precedence_over_network_mode() -> None:
    script = _load_script()
    proxy = script._parse_explicit_proxy("127.0.0.1:7897")

    assert script._network_modes("auto", proxy) == ("proxy",)
    assert script._network_modes("direct", proxy) == ("proxy",)


def test_proxy_environment_routes_rapidocr_over_http() -> None:
    script = _load_script()
    proxy = script._parse_explicit_proxy("127.0.0.1:7897")

    updates = script._environment_updates("proxy", model="rapidocr", proxy=proxy)

    assert updates["HTTP_PROXY"] == "http://127.0.0.1:7897"
    assert updates["HTTPS_PROXY"] == "http://127.0.0.1:7897"
    assert updates["ALL_PROXY"] is None


def test_proxy_environment_does_not_leak_http_proxy_into_huggingface() -> None:
    script = _load_script()
    proxy = script._parse_explicit_proxy("127.0.0.1:7897")

    updates = script._environment_updates("proxy", model="layout", proxy=proxy)

    assert updates["HTTP_PROXY"] is None
    assert updates["HTTPS_PROXY"] is None
    assert updates["ALL_PROXY"] is None


def test_direct_environment_bypasses_proxy() -> None:
    script = _load_script()
    updates = script._environment_updates("direct", model="layout", proxy=None)

    assert updates["HTTP_PROXY"] is None
    assert updates["HTTPS_PROXY"] is None
    assert updates["NO_PROXY"] == "*"


def test_temporary_environment_restores_parent_environment(monkeypatch) -> None:
    script = _load_script()
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")

    with script._temporary_environment({"HTTPS_PROXY": "http://127.0.0.1:7897"}):
        assert os.environ["HTTPS_PROXY"] == "http://127.0.0.1:7897"

    assert os.environ["HTTPS_PROXY"] == "http://127.0.0.1:9999"
