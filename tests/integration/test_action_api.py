from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.action import build_builtin_tool_registry
from nexus_core.config import Settings
from nexus_core.storage.models import (
    ActionApprovalModel,
    ActionRunModel,
    ActionStepModel,
    ModelProfileModel,
    ModelProviderModel,
    ToolCallModel,
    WorkspaceModel,
)


def _seed(client: TestClient) -> None:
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
                ModelProviderModel(
                    id="provider-a",
                    name="Provider A",
                    name_key="provider a",
                    provider_type="openai_compatible",
                    base_url="https://models.example/v1",
                    timeout_seconds=30,
                    max_retries=0,
                    requires_credential=False,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.flush()
        session.add(
            ModelProfileModel(
                id="structured-model",
                provider_id="provider-a",
                model_key="structured-model",
                display_name="Structured Model",
                can_generate=True,
                can_stream=False,
                can_embed=False,
                can_tools=False,
                can_structured_output=True,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def _seed_waiting_approval(client: TestClient) -> str:
    now = datetime.now(UTC)
    arguments = {"title": "Approved artifact", "relative_path": "reports/a.md", "content": "a"}
    args_json = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    args_hash = hashlib.sha256(args_json.encode()).hexdigest()
    with client.app.state.storage.session() as session:
        session.add(
            ActionRunModel(
                id="run-approval",
                workspace_id="workspace-a",
                goal="Create approved artifact",
                status="waiting_approval",
                current_step="approval_boundary",
                generation_model_id="structured-model",
                plan_json=None,
                cancel_requested=False,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=None,
            )
        )
        session.flush()
        session.add(
            ActionStepModel(
                id="step-approval",
                run_id="run-approval",
                step_key="tool:r0:1",
                status="waiting_approval",
                attempt_no=1,
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
        )
        session.flush()
        session.add(
            ToolCallModel(
                id="call-approval",
                run_id="run-approval",
                step_id="step-approval",
                workspace_id="workspace-a",
                tool_name="artifact.create",
                risk="write",
                args_json=args_json,
                args_hash=args_hash,
                idempotency_key=f"action:run-approval:step-approval:{args_hash[:24]}",
                status="waiting_approval",
                attempt_no=1,
                policy_decision="approval_required",
                policy_reason="Write tools require explicit approval.",
                result_json=None,
                result_ref=None,
                error_code=None,
                created_at=now,
                started_at=None,
                completed_at=None,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            ActionApprovalModel(
                id="approval-a",
                run_id="run-approval",
                tool_call_id="call-approval",
                workspace_id="workspace-a",
                status="pending",
                decision=None,
                risk="write",
                reason="Create a workspace artifact.",
                affected_resource="reports/a.md",
                requested_args_json=args_json,
                resolved_args_json=None,
                requested_at=now,
                decided_at=None,
            )
        )
        session.commit()
    return "approval-a"


def test_action_api_exposes_tools_runs_controls_and_workspace_scope(tmp_path: Path) -> None:
    registry = build_builtin_tool_registry()
    with TestClient(
        create_app(Settings(profile="test", data_dir=tmp_path), action_registry=registry),
        raise_server_exceptions=False,
    ) as client:
        _seed(client)

        tools = client.get("/api/v1/tools")
        assert tools.status_code == 200
        assert {item["name"] for item in tools.json()} >= {"workspace.search", "artifact.create"}
        assert all(item["source"] == "builtin" for item in tools.json())

        created = client.post(
            "/api/v1/action-runs",
            json={
                "workspace_id": "workspace-a",
                "goal": "Create a controlled artifact",
                "generation_model_id": "structured-model",
            },
        )
        assert created.status_code == 201
        run_id = created.json()["id"]
        assert created.json()["status"] == "pending"

        listed = client.get("/api/v1/action-runs?workspace_id=workspace-a")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [run_id]

        detail = client.get(f"/api/v1/action-runs/{run_id}/detail?workspace_id=workspace-a")
        assert detail.status_code == 200
        assert detail.json()["run"]["id"] == run_id
        assert detail.json()["tool_calls"] == []
        assert detail.json()["approvals"] == []

        hidden = client.get(f"/api/v1/action-runs/{run_id}/detail?workspace_id=workspace-b")
        assert hidden.status_code == 404
        assert hidden.json()["error"]["code"] == "ACTION_RUN_NOT_FOUND"

        cancelled = client.post(f"/api/v1/action-runs/{run_id}/cancel?workspace_id=workspace-a")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["cancel_requested"] is True


def test_action_api_resolves_approval_and_revalidates_edited_arguments(tmp_path: Path) -> None:
    registry = build_builtin_tool_registry()
    with TestClient(
        create_app(Settings(profile="test", data_dir=tmp_path), action_registry=registry),
        raise_server_exceptions=False,
    ) as client:
        _seed(client)
        approval_id = _seed_waiting_approval(client)

        foreign = client.post(
            f"/api/v1/action-approvals/{approval_id}/resolve?workspace_id=workspace-b",
            json={"decision": "approve", "arguments": None},
        )
        assert foreign.status_code == 404
        assert foreign.json()["error"]["code"] == "ACTION_APPROVAL_NOT_FOUND"

        invalid_edit = client.post(
            f"/api/v1/action-approvals/{approval_id}/resolve?workspace_id=workspace-a",
            json={"decision": "edit", "arguments": {"relative_path": "reports/a.md"}},
        )
        assert invalid_edit.status_code == 422
        assert invalid_edit.json()["error"]["code"] == "TOOL_ARGUMENTS_INVALID"

        resolved = client.post(
            f"/api/v1/action-approvals/{approval_id}/resolve?workspace_id=workspace-a",
            json={
                "decision": "edit",
                "arguments": {
                    "title": "Edited artifact",
                    "relative_path": "reports/edited.md",
                    "content": "approved",
                    "media_type": "text/markdown",
                },
            },
        )
        assert resolved.status_code == 200
        assert resolved.json()["decision"] == "edit"
        assert resolved.json()["resolved_arguments"]["title"] == "Edited artifact"

        detail = client.get("/api/v1/action-runs/run-approval/detail?workspace_id=workspace-a")
        assert detail.status_code == 200
        assert detail.json()["run"]["status"] == "pending"
        assert detail.json()["tool_calls"][0]["arguments"]["title"] == "Edited artifact"
