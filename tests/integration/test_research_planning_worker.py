from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    WorkspaceModel,
)
from sqlalchemy import select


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
        created = ResearchService(session).create_run(
            ResearchRunCreate(
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How should bounded durable research planning work?",
                generation_model_id="structured-model",
            )
        )
        return created.id


def _model_handler(
    *,
    on_scope: Callable[[], None] | None = None,
    calls: list[str],
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        system_prompt = payload["messages"][0]["content"]
        if "research_scope" in system_prompt:
            calls.append("scope")
            if on_scope is not None:
                on_scope()
            content = (
                '{"goal":"Plan durable research","constraints":["Workspace evidence only"],'
                '"success_criteria":["Bounded decomposition"]}'
            )
        else:
            calls.append("decompose")
            content = (
                '{"sub_questions":['
                '{"question":"What state must be durable?",'
                '"purpose":"Define checkpoint state.",'
                '"retrieval_query":"durable checkpoint state"},'
                '{"question":"Where are execution boundaries?",'
                '"purpose":"Define bounded nodes.",'
                '"retrieval_query":"execution boundaries bounded nodes"}'
                "]}"
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return handler


def _runtime(handler: Callable[[httpx.Request], httpx.Response]) -> ModelGatewayRuntime:
    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_research_worker_checkpoints_scope_and_decomposition(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        calls: list[str] = []
        runtime = _runtime(_model_handler(calls=calls))
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]
            assert await processor.graph.has_checkpoint(run_id) is True

            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                assert run.status == "pending"
                assert run.current_step == "planning.ready"
                assert run.planning_completed_at is not None
                assert run.lock_owner is None
                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel)
                        .where(ResearchSubQuestionModel.run_id == run_id)
                        .order_by(ResearchSubQuestionModel.ordinal.asc())
                    )
                )
                assert len(questions) == 2
                assert [question.retrieval_query for question in questions] == [
                    "durable checkpoint state",
                    "execution boundaries bounded nodes",
                ]
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_pause_after_scope_resumes_without_repeating_scope_model_call(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        calls: list[str] = []

        def request_pause() -> None:
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                run.pause_requested = True
                session.commit()

        runtime = _runtime(_model_handler(on_scope=request_pause, calls=calls))
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope"]

            with storage.session() as session:
                paused = ResearchService(session).get_run(run_id)
                assert paused.status == "paused"
                assert paused.current_step == "paused:decompose"
                assert paused.scope_json is not None
                assert paused.planning_completed_at is None
                ResearchService(session).resume_run(run_id)

            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]
            with storage.session() as session:
                resumed = ResearchService(session).get_run(run_id)
                assert resumed.status == "pending"
                assert resumed.current_step == "planning.ready"
                assert resumed.planning_completed_at is not None
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_cancel_after_scope_prevents_decomposition_model_call(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        calls: list[str] = []

        def request_cancel() -> None:
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None
                run.cancel_requested = True
                session.commit()

        runtime = _runtime(_model_handler(on_scope=request_cancel, calls=calls))
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope"]
            with storage.session() as session:
                cancelled = ResearchService(session).get_run(run_id)
                assert cancelled.status == "cancelled"
                assert cancelled.completed_at is not None
                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel).where(
                            ResearchSubQuestionModel.run_id == run_id
                        )
                    )
                )
                assert questions == []
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_queued_pause_can_resume_before_first_checkpoint(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        run_id = _create_run(storage)
        calls: list[str] = []
        runtime = _runtime(_model_handler(calls=calls))
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
        )
        try:
            with storage.session() as session:
                service = ResearchService(session)
                paused = service.request_pause(run_id)
                assert paused.status == "paused"
                assert paused.current_step == "paused:queued"
                service.resume_run(run_id)

            await processor.start()
            assert await processor.run_once(worker_id="worker-test") is True
            assert calls == ["scope", "decompose"]
            with storage.session() as session:
                resumed = ResearchService(session).get_run(run_id)
                assert resumed.status == "pending"
                assert resumed.current_step == "planning.ready"
                assert resumed.planning_completed_at is not None
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_recover_interrupted_planning_run_returns_it_to_durable_queue(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    run_id = _create_run(storage)
    now = datetime.now(UTC)
    with storage.session() as session:
        run = session.get(ResearchRunModel, run_id)
        assert run is not None
        run.status = "running"
        run.current_step = "scope_problem"
        run.lock_owner = "dead-worker"
        run.locked_at = now
        session.add(
            ResearchStepModel(
                id="step-running",
                run_id=run_id,
                step_key="scope_problem",
                status="running",
                attempt_no=1,
                started_at=now,
                completed_at=None,
                error_code=None,
                metadata_json=None,
            )
        )
        session.commit()

    runtime = _runtime(_model_handler(calls=[]))
    processor = ResearchProcessor(
        storage=storage,
        model_runtime=runtime,
        checkpoint_path=tmp_path / "runtime" / "research-checkpoints.sqlite3",
    )
    try:
        assert processor.recover_interrupted_runs() == 1
        with storage.session() as session:
            run = session.get(ResearchRunModel, run_id)
            step = session.get(ResearchStepModel, "step-running")
            assert run is not None
            assert step is not None
            assert run.status == "pending"
            assert run.error_code == "RESEARCH_INTERRUPTED"
            assert run.lock_owner is None
            assert run.locked_at is None
            assert step.status == "failed"
            assert step.error_code == "RESEARCH_INTERRUPTED"
            assert step.completed_at is not None
    finally:
        asyncio.run(runtime.close())
        storage.close()
