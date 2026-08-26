from __future__ import annotations

import pytest

_RUNTIME_ONLY_ENV_VARS = (
    "NEXUS_RUNTIME_TOKEN",
    "NEXUS_QDRANT_URL",
)


@pytest.fixture(autouse=True)
def isolate_desktop_runtime_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests independent from runtime-only variables left in a developer shell.

    Manual desktop/worker diagnostics inject an ephemeral runtime token and loopback Qdrant URL.
    Those values must not silently change test-mode Settings: product API tests should opt into a
    token explicitly, and the isolated worker health contract must not depend on a live Qdrant.
    """

    for name in _RUNTIME_ONLY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
