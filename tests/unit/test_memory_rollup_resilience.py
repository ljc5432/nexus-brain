from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from nexus_core.memory.schemas import MemoryCandidateConfirm
from nexus_core.memory.service import MemoryService
from nexus_core.model_gateway.schemas import GenerationRead, UsageRead
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    WorkspaceModel,
)


class OfflineModels:
    def get_settings(self) -> SimpleNamespace:
        return SimpleNamespace(default_generation_model_id="generation-model")

    async def generate(self, payload: object) -> GenerationRead:
        del payload
        raise RuntimeError("synthetic provider outage")


class SummaryOnlyModels:
    def get_settings(self) -> SimpleNamespace:
        return SimpleNamespace(default_generation_model_id="generation-model")

    async def generate(self, payload: object) -> GenerationRead:
        del payload
        return GenerationRead(
            text='{"summary":"Automatic five-turn rollup.","candidates":[]}',
            usage=UsageRead(),
            provider_request_id=None,
        )


def _seed_workspace(storage: StorageRuntime) -> str:
    now = datetime.now(UTC)
    conversation_id = "conversation-a"
    with storage.session() as session:
        session.add(
            WorkspaceModel(
                id="workspace-a",
                name="Workspace A",
                name_key="workspace a",
                description=None,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.flush()
        session.add(
            ConversationModel(
                id=conversation_id,
                workspace_id="workspace-a",
                title="Memory resilience",
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.commit()
    return conversation_id


def _add_turn(
    storage: StorageRuntime,
    *,
    conversation_id: str,
    turn: int,
    user_content: str,
    assistant_status: str = "completed",
) -> None:
    now = datetime.now(UTC) + timedelta(seconds=turn * 2)
    with storage.session() as session:
        session.add(
            ConversationMessageModel(
                id=f"user-{turn}",
                conversation_id=conversation_id,
                workspace_id="workspace-a",
                role="user",
                status="completed",
                mode="knowledge_only",
                content=user_content,
                original_query=user_content,
                retrieval_query=user_content,
                retrieval_trace_json=None,
                generation_model_id=None,
                error_code=None,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ConversationMessageModel(
                id=f"assistant-{turn}",
                conversation_id=conversation_id,
                workspace_id="workspace-a",
                role="assistant",
                status=assistant_status,
                mode="knowledge_only",
                content="OK" if assistant_status == "completed" else "",
                original_query=user_content,
                retrieval_query=user_content,
                retrieval_trace_json=None,
                generation_model_id=None,
                error_code=(None if assistant_status == "completed" else "MODEL_STREAM_FAILED"),
                created_at=now + timedelta(seconds=1),
                updated_at=now + timedelta(seconds=1),
            )
        )
        session.commit()


def test_rollup_is_automatic_and_survives_turn_five_model_failure(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_workspace(storage)
        for turn in range(1, 6):
            _add_turn(
                storage,
                conversation_id=conversation_id,
                turn=turn,
                user_content=(
                    "我有一个长期个人偏好 以后都统一使用 python -m pip"
                    if turn == 1
                    else f"普通对话第 {turn} 轮"
                ),
                assistant_status="failed" if turn == 5 else "completed",
            )

        with storage.session() as session:
            service = MemoryService(session, models=OfflineModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                    allow_model=False,
                )
            )
            overview = service.overview("workspace-a")
            assert overview.recent_thread_summaries[0].covered_turn_count == 5
            assert overview.recent_thread_summaries[0].version == 1
            assert len(overview.pending_candidates) == 1
            assert "python -m pip" in overview.pending_candidates[0].content

        for turn in range(6, 11):
            _add_turn(
                storage,
                conversation_id=conversation_id,
                turn=turn,
                user_content=f"普通对话第 {turn} 轮",
            )

        with storage.session() as session:
            service = MemoryService(session, models=SummaryOnlyModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                )
            )
            summary = service.overview("workspace-a").recent_thread_summaries[0]
            assert summary.covered_turn_count == 10
            assert summary.version == 2
    finally:
        storage.close()


def test_single_maintenance_call_catches_up_two_windows(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_workspace(storage)
        for turn in range(1, 11):
            _add_turn(
                storage,
                conversation_id=conversation_id,
                turn=turn,
                user_content=f"普通对话第 {turn} 轮",
            )
        with storage.session() as session:
            service = MemoryService(session, models=SummaryOnlyModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                )
            )
            summary = service.overview("workspace-a").recent_thread_summaries[0]
            assert summary.covered_turn_count == 10
            assert summary.version == 2
    finally:
        storage.close()


def test_archived_conversation_hides_summary_and_pending_but_keeps_confirmed_memory(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_workspace(storage)
        for turn in range(1, 6):
            _add_turn(
                storage,
                conversation_id=conversation_id,
                turn=turn,
                user_content=(
                    "我有一个长期个人偏好 以后都统一使用 python -m pip"
                    if turn == 1
                    else f"普通对话第 {turn} 轮"
                ),
            )

        with storage.session() as session:
            service = MemoryService(session, models=OfflineModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                    allow_model=False,
                )
            )
            candidate = service.overview("workspace-a").pending_candidates[0]
            service.confirm_candidate(
                candidate.id,
                MemoryCandidateConfirm(workspace_id="workspace-a"),
            )
            conversation = session.get(ConversationModel, conversation_id)
            assert conversation is not None
            conversation.archived_at = datetime.now(UTC)
            session.commit()

            overview = service.overview("workspace-a")
            assert overview.recent_thread_summaries == []
            assert overview.pending_candidates == []
            assert len(overview.memories) == 1
    finally:
        storage.close()
