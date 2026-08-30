from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def test_evaluation_api_lists_datasets_runs_cjk_and_reads_detail(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        datasets = client.get("/api/v1/evaluation/datasets")
        assert datasets.status_code == 200
        dataset_ids = {item["dataset_id"] for item in datasets.json()}
        assert "g10-release-candidate" in dataset_ids
        assert "cjk-retrieval-golden" in dataset_ids

        executed = client.post(
            "/api/v1/evaluation/runs",
            json={
                "dataset_id": "cjk-retrieval-golden",
                "version": "1.0.0",
                "label": "API CJK smoke",
                "strict_gate": False,
                "bindings": {},
            },
        )
        assert executed.status_code == 201, executed.text
        run_id = executed.json()["run_id"]
        assert executed.json()["status"] == "completed"

        listed = client.get("/api/v1/evaluation/runs")
        assert listed.status_code == 200
        assert listed.json()[0]["id"] == run_id

        detail = client.get(f"/api/v1/evaluation/runs/{run_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["run"]["id"] == run_id
        assert len(body["cases"]) == 6
        assert body["gate"]["status"] == "warn"
