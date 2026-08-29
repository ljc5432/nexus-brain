from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.storage.models import (
    ConversationModel,
    ResearchReportModel,
    ResearchRunModel,
    WorkspaceModel,
)


def _seed_workspaces(client: TestClient) -> None:
    now = datetime.now(UTC)
    with client.app.state.storage.session() as session:
        session.add_all(
            [
                WorkspaceModel(
                    id="workspace-a",
                    name="Workspace A",
                    name_key="workspace a",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                WorkspaceModel(
                    id="workspace-b",
                    name="Workspace B",
                    name_key="workspace b",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                ConversationModel(
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Research A",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                ConversationModel(
                    id="conversation-b",
                    workspace_id="workspace-b",
                    title="Research B",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.commit()


def test_research_api_create_list_detail_and_controls(tmp_path: Path) -> None:
    with TestClient(
        create_app(Settings(profile="test", data_dir=tmp_path)),
        raise_server_exceptions=False,
    ) as client:
        _seed_workspaces(client)

        created = client.post(
            "/api/v1/research-runs",
            json={
                "workspace_id": "workspace-a",
                "conversation_id": "conversation-a",
                "query": "Compare the durable ResearchGraph boundaries.",
                "generation_model_id": None,
            },
        )
        assert created.status_code == 201
        run_id = created.json()["id"]
        assert created.json()["status"] == "pending"
        assert created.json()["report_requested"] is True

        listed = client.get("/api/v1/research-runs?workspace_id=workspace-a")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["items"]] == [run_id]

        detail = client.get(f"/api/v1/research-runs/{run_id}/detail?workspace_id=workspace-a")
        assert detail.status_code == 200
        assert detail.json()["run"]["id"] == run_id
        assert detail.json()["steps"] == []
        assert detail.json()["sub_questions"] == []
        assert detail.json()["evidence"] == []
        assert detail.json()["claims"] == []
        assert detail.json()["report"] is None

        foreign = client.get(f"/api/v1/research-runs/{run_id}/detail?workspace_id=workspace-b")
        assert foreign.status_code == 404
        assert foreign.json()["error"]["code"] == "RESEARCH_RUN_NOT_FOUND"

        paused = client.post(f"/api/v1/research-runs/{run_id}/pause?workspace_id=workspace-a")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        assert paused.json()["pause_requested"] is True

        resumed = client.post(f"/api/v1/research-runs/{run_id}/resume?workspace_id=workspace-a")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "pending"
        assert resumed.json()["pause_requested"] is False

        cancelled = client.post(f"/api/v1/research-runs/{run_id}/cancel?workspace_id=workspace-a")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["cancel_requested"] is True

        rejected_resume = client.post(
            f"/api/v1/research-runs/{run_id}/resume?workspace_id=workspace-a"
        )
        assert rejected_resume.status_code == 409
        assert rejected_resume.json()["error"]["code"] == "RESEARCH_RUN_CANCELLED"


def test_research_api_report_serializes_validated_citation_payload(tmp_path: Path) -> None:
    with TestClient(
        create_app(Settings(profile="test", data_dir=tmp_path)),
        raise_server_exceptions=False,
    ) as client:
        _seed_workspaces(client)
        now = datetime.now(UTC)
        validation = {
            "status": "passed",
            "validator": "workspace-citation-v1",
            "cited_claim_count": 1,
            "source_count": 1,
            "sections": [],
            "claim_relations": [],
            "sources": [
                {
                    "label": "S1",
                    "evidence_id": "evidence-a",
                    "document_id": "document-a",
                    "document_title": "Research Notes",
                    "chunk_id": "chunk-a",
                    "chunk_index": 2,
                    "page": 4,
                    "element_id": "element-9",
                }
            ],
        }
        with client.app.state.storage.session() as session:
            session.add(
                ResearchRunModel(
                    id="run-report",
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    query="Produce a grounded report.",
                    status="completed",
                    current_step="report.ready",
                    pause_requested=False,
                    cancel_requested=False,
                    generation_model_id=None,
                    scope_json=json.dumps(
                        {
                            "goal": "Produce a grounded report.",
                            "constraints": ["Workspace evidence only."],
                            "success_criteria": ["Validated citations."],
                        }
                    ),
                    planning_completed_at=now,
                    evidence_completed_at=now,
                    ledger_completed_at=now,
                    report_requested=True,
                    synthesis_completed_at=now,
                    report_completed_at=now,
                    lock_owner=None,
                    locked_at=None,
                    error_code=None,
                    created_at=now,
                    started_at=now,
                    updated_at=now,
                    completed_at=now,
                )
            )
            session.flush()
            session.add(
                ResearchReportModel(
                    id="report-a",
                    run_id="run-report",
                    executive_summary="Grounded summary.",
                    findings_json=json.dumps({"schema_version": "research-report-v1"}),
                    conflicts_uncertainty="No material conflict.",
                    conclusion="Grounded conclusion.",
                    report_markdown="# Research Report\n\nGrounded [S1].",
                    citation_validation_json=json.dumps(validation),
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

        report = client.get("/api/v1/research-runs/run-report/report?workspace_id=workspace-a")
        assert report.status_code == 200
        assert "[S1]" in report.json()["report_markdown"]
        decoded = json.loads(report.json()["citation_validation_json"])
        assert decoded["validator"] == "workspace-citation-v1"
        assert decoded["sources"][0] == validation["sources"][0]

        detail = client.get("/api/v1/research-runs/run-report/detail?workspace_id=workspace-a")
        assert detail.status_code == 200
        assert detail.json()["report"]["id"] == "report-a"
        assert detail.json()["run"]["scope_json"] is not None

        hidden = client.get("/api/v1/research-runs/run-report/report?workspace_id=workspace-b")
        assert hidden.status_code == 404
