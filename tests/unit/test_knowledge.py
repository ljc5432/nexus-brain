from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from nexus_core.errors import ApiError
from nexus_core.knowledge.chunker import chunk_text
from nexus_core.knowledge.file_storage import KnowledgeFileStorage
from nexus_core.knowledge.vector_index import (
    QdrantVectorIndex,
    VectorPoint,
    collection_name_for_model,
)


def test_chunker_is_deterministic_and_overlaps() -> None:
    text = "\n\n".join(f"Paragraph {index}. " + ("x" * 90) for index in range(12))
    first = chunk_text(text, chunk_size=300, overlap=40)
    second = chunk_text(text, chunk_size=300, overlap=40)

    assert [chunk.text for chunk in first] == [chunk.text for chunk in second]
    assert len(first) > 1
    assert [chunk.index for chunk in first] == list(range(len(first)))
    assert all(chunk.text for chunk in first)


def test_file_storage_ignores_untrusted_path_components(tmp_path: Path) -> None:
    storage = KnowledgeFileStorage(tmp_path / "files", max_upload_bytes=1024)
    filename, media_type = storage.validate_upload("../../notes.md", "text/markdown", b"hello")
    stored = storage.store(
        workspace_id="workspace-1",
        document_id="document-1",
        filename=filename,
        media_type=media_type,
        content=b"hello",
    )

    assert filename == "notes.md"
    assert stored.relative_path == "workspace-1/document-1/source.md"
    assert storage.read(stored.relative_path) == b"hello"
    stored_path = storage.absolute_path(stored.relative_path)
    assert stored_path.is_relative_to((tmp_path / "files").resolve())


def test_file_storage_rejects_unsupported_or_spoofed_files(tmp_path: Path) -> None:
    storage = KnowledgeFileStorage(tmp_path / "files", max_upload_bytes=1024)
    with pytest.raises(ApiError) as unsupported:
        storage.validate_upload("archive.exe", None, b"not executable")
    assert unsupported.value.code == "FILE_TYPE_UNSUPPORTED"

    with pytest.raises(ApiError) as spoofed:
        storage.validate_upload("fake.pdf", "application/pdf", b"not a pdf")
    assert spoofed.value.code == "FILE_CONTENT_MISMATCH"


def test_qdrant_default_client_ignores_environment_proxies() -> None:
    with patch("nexus_core.knowledge.vector_index.httpx.AsyncClient") as client_factory:
        QdrantVectorIndex("http://127.0.0.1:6333")

    client_factory.assert_called_once_with(timeout=30.0, trust_env=False)


def test_qdrant_adapter_creates_upserts_and_deletes() -> None:
    requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/collections/test_collection":
            return httpx.Response(404)
        return httpx.Response(200, json={"result": True})

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        index = QdrantVectorIndex("http://127.0.0.1:6333", client)
        await index.ensure_collection("test_collection", 3)
        await index.upsert(
            "test_collection",
            [
                VectorPoint(
                    id="point-1",
                    vector=[0.1, 0.2, 0.3],
                    payload={"document_id": "document-1", "chunk_index": 0},
                )
            ],
        )
        await index.delete_document("test_collection", "document-1")
        await client.aclose()

    asyncio.run(scenario())
    assert ("PUT", "/collections/test_collection") in requests
    assert ("PUT", "/collections/test_collection/points") in requests
    assert ("POST", "/collections/test_collection/points/delete") in requests
    assert collection_name_for_model("model/abc") == "nexus_chunks_model_abc"


def test_qdrant_search_is_workspace_scoped() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(
            200,
            json={
                "result": [
                    {
                        "id": "chunk-1",
                        "score": 0.91,
                        "payload": {"workspace_id": "workspace-1"},
                    }
                ]
            },
        )

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        index = QdrantVectorIndex("http://127.0.0.1:6333", client)
        hits = await index.search(
            "test_collection",
            [0.1, 0.2, 0.3],
            workspace_id="workspace-1",
            limit=5,
        )
        assert hits[0].id == "chunk-1"
        assert hits[0].score == 0.91
        await client.aclose()

    asyncio.run(scenario())
    assert captured["path"] == "/collections/test_collection/points/search"
    assert '"key":"workspace_id"' in str(captured["body"])
    assert '"value":"workspace-1"' in str(captured["body"])
