from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MemoryCandidateModel,
    WorkspaceModel,
)


def test_memory_candidate_confirmation_and_delete_api(tmp_path: Path) -> None:
    with TestClient(create_app(Settings(profile="test", data_dir=tmp_path))) as client:
        now = datetime.now(UTC)
        with client.app.state.storage.session() as session:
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
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Memory",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            session.flush()
            session.add(
                ConversationMessageModel(
                    id="message-a",
                    conversation_id="conversation-a",
                    workspace_id="workspace-a",
                    role="user",
                    status="completed",
                    mode="knowledge_only",
                    content="Use pip with .venv.",
                    original_query="Use pip with .venv.",
                    retrieval_query="Use pip with .venv.",
                    retrieval_trace_json=None,
                    generation_model_id=None,
                    error_code=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            session.add(
                MemoryCandidateModel(
                    id="candidate-a",
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    source_message_id="message-a",
                    memory_type="preference",
                    scope_type="user_global",
                    scope_id=None,
                    content="Use pip with a project-local .venv.",
                    normalized_content="use pip with a project-local .venv.",
                    confidence=0.99,
                    reason="Explicit durable preference.",
                    status="pending",
                    confirmed_memory_id=None,
                    created_at=now,
                    reviewed_at=None,
                )
            )
            session.commit()

        overview = client.get("/api/v1/memory/overview?workspace_id=workspace-a")
        assert overview.status_code == 200
        assert overview.json()["rollup_turn_interval"] == 5
        assert len(overview.json()["pending_candidates"]) == 1

        confirmed = client.post(
            "/api/v1/memory/candidates/candidate-a/confirm",
            json={"workspace_id": "workspace-a"},
        )
        assert confirmed.status_code == 200
        memory_id = confirmed.json()["id"]

        after_confirm = client.get("/api/v1/memory/overview?workspace_id=workspace-a")
        assert after_confirm.status_code == 200
        assert after_confirm.json()["pending_candidates"] == []
        assert [item["id"] for item in after_confirm.json()["memories"]] == [memory_id]

        deleted = client.delete(f"/api/v1/memory/memories/{memory_id}?workspace_id=workspace-a")
        assert deleted.status_code == 204
        after_delete = client.get("/api/v1/memory/overview?workspace_id=workspace-a")
        assert after_delete.json()["memories"] == []
