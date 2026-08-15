from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def create_test_client(data_dir: Path) -> TestClient:
    return TestClient(
        create_app(Settings(profile="test", data_dir=data_dir)),
        raise_server_exceptions=False,
    )


def test_workspace_crud_and_active_context(tmp_path: Path) -> None:
    with create_test_client(tmp_path) as client:
        storage = client.get("/api/v1/storage/status")
        assert storage.status_code == 200
        assert storage.json()["journal_mode"] == "wal"
        assert storage.json()["foreign_keys"] is True

        created = client.post(
            "/api/v1/workspaces",
            json={"name": "Research", "description": "Primary research workspace"},
        )
        assert created.status_code == 201
        workspace = created.json()
        workspace_id = workspace["id"]

        context = client.get("/api/v1/workspace-context")
        assert context.status_code == 200
        assert context.json()["workspace_id"] == workspace_id

        updated = client.patch(
            f"/api/v1/workspaces/{workspace_id}",
            json={"name": "Research Lab"},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Research Lab"

        listed = client.get("/api/v1/workspaces")
        assert [item["id"] for item in listed.json()["items"]] == [workspace_id]


def test_workspace_persists_across_api_restart(tmp_path: Path) -> None:
    with create_test_client(tmp_path) as first_client:
        first = first_client.post("/api/v1/workspaces", json={"name": "Persistent"})
        assert first.status_code == 201
        workspace_id = first.json()["id"]

    # A new FastAPI app means a new engine/process lifetime while the same
    # AppData directory remains.
    with create_test_client(tmp_path) as second_client:
        listed = second_client.get("/api/v1/workspaces")
        assert [item["id"] for item in listed.json()["items"]] == [workspace_id]
        context = second_client.get("/api/v1/workspace-context")
        assert context.json()["workspace_id"] == workspace_id


def test_archive_releases_name_and_repairs_active_context(tmp_path: Path) -> None:
    with create_test_client(tmp_path) as client:
        first = client.post("/api/v1/workspaces", json={"name": "Alpha"}).json()
        second = client.post("/api/v1/workspaces", json={"name": "Beta"}).json()

        selected = client.put(
            "/api/v1/workspace-context",
            json={"workspace_id": first["id"]},
        )
        assert selected.status_code == 200

        archived = client.post(f"/api/v1/workspaces/{first['id']}/archive")
        assert archived.status_code == 200
        assert archived.json()["archived_at"] is not None

        context = client.get("/api/v1/workspace-context").json()
        assert context["workspace_id"] == second["id"]

        reused = client.post("/api/v1/workspaces", json={"name": "Alpha"})
        assert reused.status_code == 201

        active = client.get("/api/v1/workspaces").json()["items"]
        assert {item["name"] for item in active} == {"Alpha", "Beta"}

        all_rows = client.get("/api/v1/workspaces?include_archived=true").json()["items"]
        assert len(all_rows) == 3


def test_duplicate_active_name_and_invalid_context_are_rejected(tmp_path: Path) -> None:
    with create_test_client(tmp_path) as client:
        created = client.post("/api/v1/workspaces", json={"name": "Agent Lab"})
        assert created.status_code == 201

        duplicate = client.post("/api/v1/workspaces", json={"name": "  agent   lab  "})
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "WORKSPACE_NAME_CONFLICT"

        missing = client.put(
            "/api/v1/workspace-context",
            json={"workspace_id": "00000000-0000-0000-0000-000000000000"},
        )
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"


def test_database_is_created_only_under_app_data_directory(tmp_path: Path) -> None:
    with create_test_client(tmp_path) as client:
        status = client.get("/api/v1/storage/status").json()

    assert Path(status["database_path"]) == tmp_path / "database" / "nexus-brain.db"
    assert not (tmp_path / "nexus-brain.db").exists()
