from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_worker.main import create_worker_app


def test_api_runtime_contract(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health/live").json() == {"status": "alive", "service": "api"}
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert client.get("/version").json()["service"] == "api"


def test_worker_runtime_contract(tmp_path: Path) -> None:
    app = create_worker_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health/live").json() == {"status": "alive", "service": "worker"}
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert client.get("/version").json()["service"] == "worker"


def test_runtime_shutdown_requires_ephemeral_token(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", runtime_token="expected-token", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        denied = client.post("/runtime/shutdown")
        assert denied.status_code == 401

        allowed = client.post(
            "/runtime/shutdown",
            headers={"X-Nexus-Runtime-Token": "expected-token"},
        )
        assert allowed.status_code == 200
        assert allowed.json()["status"] == "shutting_down"
