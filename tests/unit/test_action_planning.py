from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from nexus_core.action import ActionRunCreate, ActionService, build_builtin_tool_registry
from nexus_core.action.planning import ActionPlanningCoordinator
from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ModelProfileModel, ModelProviderModel, WorkspaceModel


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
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


def test_action_planner_fails_closed_when_model_repeatedly_invents_tool(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["response_format"]["type"] == "json_object"
        content = json.dumps(
            {
                "summary": "unsafe invented plan",
                "steps": [
                    {
                        "objective": "run shell",
                        "tool_name": "shell.exec",
                        "arguments": {"command": "whoami"},
                        "reason": "invented capability",
                        "success_criteria": "command runs",
                    }
                ],
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        transport = httpx.MockTransport(handler)
        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=transport),
        )
        try:
            with storage.session() as session:
                created = ActionService(session).create_run(
                    ActionRunCreate(
                        workspace_id="workspace-a",
                        goal="Run an unsafe invented tool",
                        generation_model_id="structured-model",
                    )
                )
            planning = ActionPlanningCoordinator(
                storage=storage,
                model_runtime=runtime,
                registry=build_builtin_tool_registry(),
            )
            with pytest.raises(ApiError) as exc_info:
                await planning.ensure_plan(created.id)
            assert exc_info.value.code == "ACTION_PLAN_INVALID"
            with storage.session() as session:
                detail = ActionService(session).get_detail(created.id)
                assert detail.tool_calls == []
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
