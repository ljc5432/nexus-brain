from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.storage.models import DocumentChunkModel, DocumentModel, WorkspaceModel


def create_client(data_dir: Path) -> TestClient:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    return TestClient(
        create_app(
            Settings(profile="test", data_dir=data_dir, max_upload_bytes=1024 * 1024),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(transport=transport),
        ),
        raise_server_exceptions=False,
    )


def test_retrieval_api_runs_lexical_only_when_qdrant_is_not_configured(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    with create_client(tmp_path) as client:
        storage = client.app.state.storage
        with storage.session() as session:
            session.add(
                WorkspaceModel(
                    id="workspace-a",
                    name="Workspace",
                    name_key="workspace",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            session.flush()
            session.add(
                DocumentModel(
                    id="document-a",
                    workspace_id="workspace-a",
                    title="Exact Errors",
                    original_filename="errors.md",
                    media_type="text/markdown",
                    content_hash="hash",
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
            text = "DOCUMENT_ENGINE_FAILED identifies an advanced parser failure."
            session.add(
                DocumentChunkModel(
                    id="chunk-a",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=0,
                    text=text,
                    content_hash="chunk-hash",
                    char_count=len(text),
                    metadata_json=json.dumps(
                        {
                            "pages": [1],
                            "heading_path": ["Errors"],
                            "element_ids": ["e0"],
                            "parent_key": "section:e0",
                        }
                    ),
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

        response = client.post(
            "/api/v1/retrieval/query",
            json={
                "workspace_id": "workspace-a",
                "query": "DOCUMENT_ENGINE_FAILED",
                "top_k": 5,
            },
        )

        assert response.status_code == 200
        body = response.json()
        assert body["hits"][0]["chunk_id"] == "chunk-a"
        assert body["hits"][0]["lexical_rank"] == 1
        assert body["trace"]["dense_candidates"] == 0
        assert body["trace"]["lexical_candidates"] == 1
        assert body["trace"]["warnings"]
