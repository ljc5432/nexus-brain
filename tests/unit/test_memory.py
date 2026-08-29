from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from nexus_core.memory.schemas import (
    MemoryCandidateConfirm,
    MemoryCandidateReject,
    MemoryUpdate,
)
from nexus_core.memory.service import MemoryService
from nexus_core.model_gateway.schemas import GenerationRead, UsageRead
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MemoryModel,
    WorkspaceModel,
)


class FakeModels:
    def get_settings(self) -> SimpleNamespace:
        return SimpleNamespace(default_generation_model_id="generation-model")

    async def generate(self, payload: object) -> GenerationRead:
        del payload
        return GenerationRead(
            text=(
                '{"summary":"User is developing Nexus-Brain S7 with a cost-aware five-turn '
                'summary cadence.","candidates":[{"memory_type":"preference",'
                '"scope_type":"user_global","content":"Use pip with a project-local .venv for '
                'Python dependencies.","confidence":0.98,"reason":"The user explicitly stated '
                'this stable development preference."}]}'
            ),
            usage=UsageRead(),
            provider_request_id=None,
        )


def _seed_conversation(storage: StorageRuntime) -> str:
    now = datetime.now(UTC)
    conversation_id = "conversation-a"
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
        session.add(
            ConversationModel(
                id=conversation_id,
                workspace_id="workspace-a",
                title="S7",
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.flush()
        for turn in range(5):
            user_time = now + timedelta(seconds=turn * 2)
            assistant_time = user_time + timedelta(seconds=1)
            session.add(
                ConversationMessageModel(
                    id=f"user-{turn}",
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                    role="user",
                    status="completed",
                    mode="knowledge_only",
                    content=f"Turn {turn}: keep the project cost-aware.",
                    original_query=f"Turn {turn}",
                    retrieval_query=f"Turn {turn}",
                    retrieval_trace_json=None,
                    generation_model_id=None,
                    error_code=None,
                    created_at=user_time,
                    updated_at=user_time,
                )
            )
            session.add(
                ConversationMessageModel(
                    id=f"assistant-{turn}",
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                    role="assistant",
                    status="completed",
                    mode="knowledge_only",
                    content=f"Assistant response {turn}",
                    original_query=f"Turn {turn}",
                    retrieval_query=f"Turn {turn}",
                    retrieval_trace_json=None,
                    generation_model_id=None,
                    error_code=None,
                    created_at=assistant_time,
                    updated_at=assistant_time,
                )
            )
        session.commit()
    return conversation_id


def test_five_turn_rollup_creates_pending_candidate_and_summary(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_conversation(storage)
        with storage.session() as session:
            service = MemoryService(session, models=FakeModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                )
            )
            overview = service.overview("workspace-a")
            assert overview.rollup_turn_interval == 5
            assert len(overview.recent_thread_summaries) == 1
            assert overview.recent_thread_summaries[0].covered_turn_count == 5
            assert overview.recent_thread_summaries[0].version == 1
            assert len(overview.pending_candidates) == 1
            assert overview.memories == []

            context = service.context_for_query(
                conversation_id=conversation_id,
                workspace_id="workspace-a",
                query="How should Python dependencies be installed?",
            )
            assert context.thread_summary is not None
            assert context.recent_messages == []
            assert context.memory_lines == []
    finally:
        storage.close()


def test_confirm_edit_delete_and_workspace_scope_are_safe(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_conversation(storage)
        with storage.session() as session:
            service = MemoryService(session, models=FakeModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                )
            )
            candidate = service.overview("workspace-a").pending_candidates[0]
            confirmed = service.confirm_candidate(
                candidate.id,
                MemoryCandidateConfirm(
                    workspace_id="workspace-a",
                    scope_type="workspace",
                ),
            )
            assert confirmed.scope_type == "workspace"
            assert service.overview("workspace-b").memories == []

            context = service.context_for_query(
                conversation_id=conversation_id,
                workspace_id="workspace-a",
                query="Python dependency preference",
            )
            assert confirmed.id in context.selected_memory_ids

            replacement = service.update_memory(
                confirmed.id,
                MemoryUpdate(
                    workspace_id="workspace-a",
                    content="Use pip and a project-local .venv; do not use uv.",
                ),
            )
            assert replacement.supersedes_id == confirmed.id
            old = session.get(MemoryModel, confirmed.id)
            assert old is not None
            assert old.superseded_by == replacement.id
            assert [item.id for item in service.overview("workspace-a").memories] == [
                replacement.id
            ]

            service.delete_memory(replacement.id, workspace_id="workspace-a")
            assert service.overview("workspace-a").memories == []
            after_delete = service.context_for_query(
                conversation_id=conversation_id,
                workspace_id="workspace-a",
                query="Python dependency preference",
            )
            assert after_delete.memory_lines == []
    finally:
        storage.close()


def test_rejected_candidate_never_becomes_memory(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        conversation_id = _seed_conversation(storage)
        with storage.session() as session:
            service = MemoryService(session, models=FakeModels())  # type: ignore[arg-type]
            asyncio.run(
                service.maybe_rollup(
                    conversation_id=conversation_id,
                    workspace_id="workspace-a",
                )
            )
            candidate = service.overview("workspace-a").pending_candidates[0]
            service.reject_candidate(
                candidate.id,
                MemoryCandidateReject(workspace_id="workspace-a"),
            )
            overview = service.overview("workspace-a")
            assert overview.pending_candidates == []
            assert overview.memories == []
    finally:
        storage.close()
