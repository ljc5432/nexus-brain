from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.planning import ResearchPlanningCoordinator
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchStepModel,
    WorkspaceModel,
)
from sqlalchemy import select


def _seed_planning(storage: StorageRuntime) -> None:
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
        session.add_all(
            [
                ConversationModel(
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Research",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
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
                ),
            ]
        )
        session.commit()


def _create_run(storage: StorageRuntime) -> str:
    with storage.session() as session:
        run = ResearchService(session).create_run(
            ResearchRunCreate(
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="Compare the S8 research planning architecture.",
                generation_model_id="structured-model",
            )
        )
        return run.id


def test_planning_persists_scope_and_decomposition_without_duplicate_model_calls(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_planning(storage)
        run_id = _create_run(storage)
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            system_prompt = payload["messages"][0]["content"]
            if "research_scope" in system_prompt:
                calls.append("scope")
                assert payload["max_tokens"] == 900
                content = (
                    '{"goal":"Compare S8 planning","constraints":["Workspace evidence only"],'
                    '"success_criteria":["Bounded plan"]}'
                )
            else:
                calls.append("decompose")
                assert payload["max_tokens"] == 4096
                content = (
                    '{"sub_questions":['
                    '{"question":"What is the durable runtime contract?",'
                    '"purpose":"Inspect execution semantics.",'
                    '"retrieval_query":"durable runtime checkpoint state"},'
                    '{"question":"How is planning bounded?",'
                    '"purpose":"Inspect decomposition limits.",'
                    '"retrieval_query":"bounded decomposition limits"}'
                    "]}"
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        coordinator = ResearchPlanningCoordinator(storage=storage, model_runtime=runtime)
        try:
            scope = await coordinator.scope(run_id)
            decomposition, ids = await coordinator.decompose(run_id, scope=scope)
            assert scope.goal == "Compare S8 planning"
            assert len(decomposition.sub_questions) == 2
            assert decomposition.sub_questions[0].retrieval_query == (
                "durable runtime checkpoint state"
            )
            assert len(ids) == 2

            scope_again = await coordinator.scope(run_id)
            decomposition_again, ids_again = await coordinator.decompose(
                run_id,
                scope=scope_again,
            )
            assert scope_again == scope
            assert decomposition_again == decomposition
            assert ids_again == ids
            assert calls == ["scope", "decompose"]

            with storage.session() as session:
                run = ResearchService(session).get_run(run_id)
                assert run.scope_json is not None
                steps = list(
                    session.scalars(
                        select(ResearchStepModel)
                        .where(ResearchStepModel.run_id == run_id)
                        .order_by(ResearchStepModel.started_at.asc())
                    )
                )
                assert [step.step_key for step in steps] == ["scope_problem", "decompose"]
                assert all(step.status == "completed" for step in steps)
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_research_control_contract_pauses_resumes_and_cancels_pending_run(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_planning(storage)
        run_id = _create_run(storage)
        with storage.session() as session:
            service = ResearchService(session)
            paused = service.request_pause(run_id, workspace_id="workspace-a")
            assert paused.status == "paused"
            assert paused.pause_requested is True

            resumed = service.resume_run(run_id, workspace_id="workspace-a")
            assert resumed.status == "pending"
            assert resumed.pause_requested is False

            cancelled = service.request_cancel(run_id, workspace_id="workspace-a")
            assert cancelled.status == "cancelled"
            assert cancelled.cancel_requested is True
            assert cancelled.completed_at is not None
    finally:
        storage.close()


def test_planning_uses_deterministic_fallback_after_repeated_empty_scope_output(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed_planning(storage)
        run_id = _create_run(storage)
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": ""}}], "usage": {}},
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        coordinator = ResearchPlanningCoordinator(storage=storage, model_runtime=runtime)
        try:
            scope = await coordinator.scope(run_id)
            assert calls == 2
            assert scope.goal == "Compare the S8 research planning architecture."

            with storage.session() as session:
                step = session.scalar(
                    select(ResearchStepModel).where(
                        ResearchStepModel.run_id == run_id,
                        ResearchStepModel.step_key == "scope_problem",
                    )
                )
                assert step is not None
                assert step.status == "completed"
                assert step.metadata_json is not None
                assert json.loads(step.metadata_json) == {
                    "fallback": True,
                    "reason": "MODEL_STRUCTURED_OUTPUT_EMPTY",
                }
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
