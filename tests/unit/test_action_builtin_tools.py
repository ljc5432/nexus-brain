from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from nexus_core.action import (
    ARTIFACT_WRITE,
    TASK_WRITE,
    WORKSPACE_READ,
    ToolExecutionService,
    ToolInvocationContext,
    build_builtin_tool_registry,
)
from nexus_core.action.schemas import WorkspaceSearchHit, WorkspaceSearchOutput
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import DocumentChunkModel, DocumentModel, WorkspaceModel


class FakeSearchBackend:
    async def search(
        self,
        *,
        workspace_id: str,
        query: str,
        top_k: int,
    ) -> WorkspaceSearchOutput:
        return WorkspaceSearchOutput(
            workspace_id=workspace_id,
            query=query,
            hits=[
                WorkspaceSearchHit(
                    chunk_id="chunk-a",
                    document_id="doc-a",
                    chunk_index=0,
                    text="retrieval result",
                    final_rank=1,
                    fusion_score=0.5,
                )
            ][:top_k],
            warnings=[],
        )


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        session.add_all(
            [
                WorkspaceModel(
                    id="workspace-a",
                    name="A",
                    name_key="a",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                WorkspaceModel(
                    id="workspace-b",
                    name="B",
                    name_key="b",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.flush()
        session.add(
            DocumentModel(
                id="doc-a",
                workspace_id="workspace-a",
                title="Doc A",
                original_filename="a.md",
                media_type="text/markdown",
                content_hash="a" * 64,
                file_size=100,
                status="ready",
                chunk_count=1,
                embedding_model_id=None,
                qdrant_collection=None,
                embedding_dimensions=None,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.flush()
        session.add(
            DocumentChunkModel(
                id="chunk-a",
                document_id="doc-a",
                workspace_id="workspace-a",
                chunk_index=0,
                text="hello workspace",
                content_hash="b" * 64,
                char_count=15,
                metadata_json=json.dumps({"pages": [1]}),
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_builtin_read_tools_are_workspace_bound_and_search_uses_injected_backend(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    try:
        registry = build_builtin_tool_registry()
        service = ToolExecutionService(registry)
        with storage.session() as session:
            context = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=AppPaths.resolve(tmp_path / "appdata"),
                granted_permissions=frozenset({WORKSPACE_READ}),
                search_backend=FakeSearchBackend(),
            )
            listed = asyncio.run(service.execute("workspace.list", {}, context))
            assert listed.model_dump()["documents"][0]["document_id"] == "doc-a"

            read = asyncio.run(service.execute("workspace.read", {"document_id": "doc-a"}, context))
            assert read.model_dump()["chunks"][0]["text"] == "hello workspace"

            searched = asyncio.run(
                service.execute("workspace.search", {"query": "hello", "top_k": 1}, context)
            )
            assert searched.model_dump()["hits"][0]["chunk_id"] == "chunk-a"

            other_context = ToolInvocationContext(
                session=session,
                workspace_id="workspace-b",
                app_paths=AppPaths.resolve(tmp_path / "appdata"),
                granted_permissions=frozenset({WORKSPACE_READ}),
            )
            with pytest.raises(ApiError) as exc_info:
                asyncio.run(
                    service.execute("workspace.read", {"document_id": "doc-a"}, other_context)
                )
            assert exc_info.value.code == "WORKSPACE_DOCUMENT_NOT_FOUND"
    finally:
        storage.close()


def test_write_tools_require_approval_and_persist_workspace_scoped_state(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    _seed(storage)
    try:
        registry = build_builtin_tool_registry()
        service = ToolExecutionService(registry)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        with storage.session() as session:
            unapproved = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=paths,
                granted_permissions=frozenset({ARTIFACT_WRITE, TASK_WRITE}),
            )
            with pytest.raises(ApiError) as exc_info:
                asyncio.run(
                    service.execute(
                        "artifact.create",
                        {
                            "title": "Report",
                            "relative_path": "reports/report.md",
                            "content": "v1",
                        },
                        unapproved,
                    )
                )
            assert exc_info.value.code == "TOOL_APPROVAL_REQUIRED"

            approved = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=paths,
                granted_permissions=frozenset({ARTIFACT_WRITE, TASK_WRITE}),
                approval_granted=True,
            )
            artifact = asyncio.run(
                service.execute(
                    "artifact.create",
                    {
                        "title": "Report",
                        "relative_path": "reports/report.md",
                        "content": "v1",
                    },
                    approved,
                )
            ).model_dump()
            assert artifact["version"] == 1
            artifact_path = (
                paths.artifacts_dir / "workspaces" / "workspace-a" / "reports" / "report.md"
            )
            assert artifact_path.read_text(encoding="utf-8") == "v1"

            updated = asyncio.run(
                service.execute(
                    "artifact.write",
                    {"artifact_id": artifact["artifact_id"], "content": "v2"},
                    approved,
                )
            ).model_dump()
            assert updated["version"] == 2
            assert artifact_path.read_text(encoding="utf-8") == "v2"

            task = asyncio.run(
                service.execute(
                    "task.create",
                    {"title": "Review report", "description": "Check citations"},
                    approved,
                )
            ).model_dump()
            assert task["status"] == "todo"
            task = asyncio.run(
                service.execute(
                    "task.update",
                    {"task_id": task["task_id"], "status": "done"},
                    approved,
                )
            ).model_dump()
            assert task["status"] == "done"

            cross_workspace = ToolInvocationContext(
                session=session,
                workspace_id="workspace-b",
                app_paths=paths,
                granted_permissions=frozenset({ARTIFACT_WRITE, TASK_WRITE}),
                approval_granted=True,
            )
            with pytest.raises(ApiError) as exc_info:
                asyncio.run(
                    service.execute(
                        "artifact.write",
                        {"artifact_id": artifact["artifact_id"], "content": "leak"},
                        cross_workspace,
                    )
                )
            assert exc_info.value.code == "ARTIFACT_NOT_FOUND"
    finally:
        storage.close()
