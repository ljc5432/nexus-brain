from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings


def _case() -> dict[str, object]:
    return {
        "case_id": "feedback-regression-001",
        "subject": "research",
        "adapter": "research_golden",
        "input": {"expectation_case_id": "10_citation_resolution"},
        "expected": {},
        "tags": ["feedback"],
        "metric_config": {},
    }


def test_feedback_requires_human_review_before_becoming_confirmed_eval_case(tmp_path: Path) -> None:
    app = create_app(Settings(profile="test", data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        workspace = client.post("/api/v1/workspaces", json={"name": "Feedback Lab"}).json()
        workspace_id = workspace["id"]

        created = client.post(
            "/api/v1/evaluation/feedback",
            json={
                "workspace_id": workspace_id,
                "source_type": "evaluation",
                "source_run_id": "00000000-0000-0000-0000-000000000001",
                "rating": "down",
                "reason": "This behavior should become a regression case.",
                "proposed_case": _case(),
            },
        )
        assert created.status_code == 201, created.text
        candidate = created.json()
        assert candidate["status"] == "pending"
        assert candidate["confirmed_case"] is None

        confirmed = client.post(
            f"/api/v1/evaluation/feedback/{candidate['id']}/review?workspace_id={workspace_id}",
            json={
                "decision": "confirm",
                "reviewer_note": "Reviewed for regression coverage.",
                "confirmed_case": _case(),
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "confirmed"
        assert confirmed.json()["confirmed_case"]["case_id"] == "feedback-regression-001"

        repeated = client.post(
            f"/api/v1/evaluation/feedback/{candidate['id']}/review?workspace_id={workspace_id}",
            json={"decision": "reject", "reviewer_note": None, "confirmed_case": None},
        )
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "EVAL_FEEDBACK_ALREADY_REVIEWED"
