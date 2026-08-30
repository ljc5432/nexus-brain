from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from nexus_agent_runtime.action_graph import ActionProcessor
from nexus_core.action import (
    ActionRunCreate,
    ActionService,
    ApprovalResolveInput,
    build_builtin_tool_registry,
)
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.paths import AppPaths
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


def _create_run(storage: StorageRuntime, goal: str = "Create an approved report") -> str:
    with storage.session() as session:
        return (
            ActionService(session)
            .create_run(
                ActionRunCreate(
                    workspace_id="workspace-a",
                    goal=goal,
                    generation_model_id="structured-model",
                )
            )
            .id
        )


def _runtime(handler: Callable[[httpx.Request], httpx.Response]) -> ModelGatewayRuntime:
    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_action_worker_waits_for_approval_and_resumes_without_replanning(tmp_path: Path) -> None:
    async def scenario() -> None:
        calls: list[str] = []

        def handler(_: httpx.Request) -> httpx.Response:
            calls.append("plan")
            content = json.dumps(
                {
                    "summary": "Create one artifact",
                    "steps": [
                        {
                            "objective": "Create report",
                            "tool_name": "artifact.create",
                            "arguments": {
                                "title": "Approved report",
                                "relative_path": "reports/approved.md",
                                "content": "approved",
                                "media_type": "text/markdown",
                            },
                            "reason": "Persist the requested report",
                            "success_criteria": "Artifact exists in the workspace sandbox",
                        }
                    ],
                }
            )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        runtime = _runtime(handler)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        processor = ActionProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
            checkpoint_path=tmp_path / "runtime" / "action-checkpoints.sqlite3",
        )
        registry = build_builtin_tool_registry()
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-action") is True
            assert calls == ["plan"]
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                assert detail.run.status == "waiting_approval"
                assert len(detail.approvals) == 1
                approval_id = detail.approvals[0].id
                ActionService(session, registry=registry).resolve_approval(
                    approval_id,
                    ApprovalResolveInput(decision="approve"),
                )

            assert await processor.run_once(worker_id="worker-action") is True
            assert calls == ["plan"]
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                assert detail.run.status == "completed"
                assert len(detail.tool_calls) == 1
                assert detail.tool_calls[0].status == "completed"
            artifact = (
                paths.artifacts_dir / "workspaces" / "workspace-a" / "reports" / "approved.md"
            )
            assert artifact.read_text(encoding="utf-8") == "approved"
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_rejected_approval_triggers_only_one_bounded_replan(tmp_path: Path) -> None:
    async def scenario() -> None:
        calls: list[int] = []

        def handler(_: httpx.Request) -> httpx.Response:
            calls.append(len(calls) + 1)
            if len(calls) == 1:
                step = {
                    "objective": "Create report",
                    "tool_name": "artifact.create",
                    "arguments": {
                        "title": "Rejected report",
                        "relative_path": "reports/rejected.md",
                        "content": "rejected",
                        "media_type": "text/markdown",
                    },
                    "reason": "First write choice",
                    "success_criteria": "Artifact exists",
                }
            else:
                step = {
                    "objective": "Create follow-up task",
                    "tool_name": "task.create",
                    "arguments": {"title": "Review action plan"},
                    "reason": "Safe alternative after rejection",
                    "success_criteria": "Task exists",
                }
            content = json.dumps({"summary": "bounded plan", "steps": [step]})
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        runtime = _runtime(handler)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        processor = ActionProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
            checkpoint_path=tmp_path / "runtime" / "action-checkpoints.sqlite3",
        )
        registry = build_builtin_tool_registry()
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-action") is True
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                first_approval = detail.approvals[0].id
                ActionService(session, registry=registry).resolve_approval(
                    first_approval,
                    ApprovalResolveInput(decision="reject"),
                )
            assert await processor.run_once(worker_id="worker-action") is True
            assert calls == [1, 2]
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                assert detail.run.status == "waiting_approval"
                assert detail.run.plan is not None
                assert detail.run.plan.revision == 1
                assert len(detail.approvals) == 2
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
