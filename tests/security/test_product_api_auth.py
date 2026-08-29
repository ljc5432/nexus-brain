from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.model_gateway.credentials import MemoryCredentialStore


def test_tauri_runtime_token_protects_product_api_but_not_health(tmp_path: Path) -> None:
    runtime_token = "runtime-" + tmp_path.name
    app = create_app(
        Settings(profile="test", runtime_token=runtime_token, data_dir=tmp_path),
        credential_store=MemoryCredentialStore(),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health/ready").status_code == 200

        denied = client.get("/api/v1/workspaces")
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "RUNTIME_AUTH_FAILED"

        denied_research = client.get("/api/v1/research-runs?workspace_id=workspace-a")
        assert denied_research.status_code == 401
        assert denied_research.json()["error"]["code"] == "RUNTIME_AUTH_FAILED"

        allowed = client.get(
            "/api/v1/workspaces",
            headers={"X-Nexus-Runtime-Token": runtime_token},
        )
        assert allowed.status_code == 200
