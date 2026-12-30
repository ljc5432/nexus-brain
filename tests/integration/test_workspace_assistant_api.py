from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    ModelSettingsModel,
    WorkspaceModel,
)


def _transport(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/chat/completions"):
        body = (
            'data: {"choices":[{"delta":{"content":"The parser error is grounded [S1]."}}]}\n\n'
            'data: {"usage":{"prompt_tokens":10,"completion_tokens":8,"total_tokens":18}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    return httpx.Response(200, json={"data": []})


def create_client(data_dir: Path) -> TestClient:
    transport = httpx.MockTransport(_transport)
    return TestClient(
        create_app(
            Settings(profile="test", data_dir=data_dir, max_upload_bytes=1024 * 1024),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(transport=transport),
        ),
        raise_server_exceptions=False,
    )


def _seed(client: TestClient) -> None:
    now = datetime.now(UTC)
    storage = client.app.state.storage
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
        session.add(
            ModelProviderModel(
                id="provider-a",
                name="Provider",
                name_key="provider",
                provider_type="openai_compatible",
                base_url="https://example.invalid/v1",
                timeout_seconds=30,
                max_retries=0,
                requires_credential=False,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            ModelProfileModel(
                id="generation-model",
                provider_id="provider-a",
                model_key="deepseek-chat",
                display_name="DeepSeek",
                can_generate=True,
                can_stream=True,
                can_embed=False,
                can_tools=False,
                can_structured_output=False,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            DocumentModel(
                id="document-a",
                workspace_id="workspace-a",
                title="Parser Errors",
                original_filename="errors.md",
                media_type="text/markdown",
                content_hash="hash-document",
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
                content_hash="hash-chunk",
                char_count=len(text),
                metadata_json=json.dumps(
                    {
                        "pages": [2],
                        "element_ids": ["element-7"],
                        "heading_path": ["Errors"],
                        "parent_key": "section:errors",
                    }
                ),
                created_at=now,
                updated_at=now,
            )
        )
        settings = session.get(ModelSettingsModel, 1)
        assert settings is not None
        settings.default_generation_model_id = "generation-model"
        settings.updated_at = now
        session.commit()


def test_grounded_stream_persists_conversation_and_validated_citation(tmp_path: Path) -> None:
    with create_client(tmp_path) as client:
        _seed(client)
        created = client.post(
            "/api/v1/conversations",
            json={"workspace_id": "workspace-a"},
        )
        assert created.status_code == 201
        conversation_id = created.json()["id"]

        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages/stream",
            json={
                "query": "What does DOCUMENT_ENGINE_FAILED identify?",
                "mode": "knowledge_only",
            },
        )
        assert response.status_code == 200
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        assert any(event["type"] == "retrieval" for event in events)
        completed = next(event for event in events if event["type"] == "completed")
        assert completed["message"]["status"] == "completed"
        assert completed["message"]["citations"][0]["document_id"] == "document-a"
        assert completed["message"]["citations"][0]["chunk_id"] == "chunk-a"
        assert completed["message"]["citations"][0]["page"] == 2
        assert completed["message"]["citations"][0]["element_id"] == "element-7"

        thread = client.get(f"/api/v1/conversations/{conversation_id}")
        assert thread.status_code == 200
        messages = thread.json()["messages"]
        assert [message["role"] for message in messages] == ["user", "assistant"]
        assert messages[1]["citations"][0]["chunk_index"] == 0


def test_knowledge_only_returns_no_evidence_without_calling_model(tmp_path: Path) -> None:
    with create_client(tmp_path) as client:
        _seed(client)
        created = client.post(
            "/api/v1/conversations",
            json={"workspace_id": "workspace-a"},
        )
        conversation_id = created.json()["id"]

        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages/stream",
            json={
                "query": "A completely unrelated query with no matching workspace evidence",
                "mode": "knowledge_only",
            },
        )
        assert response.status_code == 200
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        final = events[-1]
        assert final["type"] == "no_evidence"
        assert "没有找到足够可靠的证据" in final["message"]["content"]
        assert final["message"]["citations"] == []


def test_strong_product_path_rewrites_queries_and_preserves_citations(tmp_path: Path) -> None:
    rewrites: list[dict[str, object]] = []

    def transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if request.url.path.endswith("/chat/completions") and not payload.get("stream"):
            rewrites.append(payload)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "queries": [
                                            "advanced parser failure",
                                            "DOCUMENT_ENGINE_FAILED parser",
                                            "parser failure identifiers",
                                        ]
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 12, "total_tokens": 22},
                },
            )
        return _transport(request)

    with TestClient(
        create_app(
            Settings(profile="test", data_dir=tmp_path),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
        ),
        raise_server_exceptions=False,
    ) as client:
        _seed(client)
        conversation = client.post(
            "/api/v1/conversations", json={"workspace_id": "workspace-a"}
        ).json()["id"]
        response = client.post(
            f"/api/v1/conversations/{conversation}/messages/stream",
            json={
                "query": "What does DOCUMENT_ENGINE_FAILED identify?",
                "mode": "knowledge_only",
                "retrieval_strategy": "strong",
            },
        )
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        retrieval = next(item["retrieval"] for item in events if item["type"] == "retrieval")
        assert len(rewrites) == 1
        assert len(retrieval["retrieval_queries"]) == 4
        assert retrieval["strategy_id"] == "bounded-multiquery-hybrid-rrf-neighbor-v1"
        completed = next(item for item in events if item["type"] == "completed")
        assert completed["message"]["citations"][0]["chunk_id"] == "chunk-a"
        assert completed["message"]["citations"][0]["page"] == 2


def test_strong_keeps_sources_nine_through_twenty_four_in_stream_prompt(tmp_path: Path) -> None:
    prompts: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if not payload.get("stream"):
            content = json.dumps({"queries": ["groupalpha", "groupbeta", "groupgamma"]})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
                },
            )
        prompts.append(payload["messages"][0]["content"])
        return httpx.Response(
            200,
            text=(
                'data: {"choices":[{"delta":{"content":"Later evidence [S9] [S24]."}}]}\n\n'
                'data: {"usage":{"prompt_tokens":10,"completion_tokens":8,"total_tokens":18}}\n\n'
                "data: [DONE]\n\n"
            ),
            headers={"content-type": "text/event-stream"},
        )

    with TestClient(
        create_app(
            Settings(profile="test", data_dir=tmp_path),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
        ),
        raise_server_exceptions=False,
    ) as client:
        _seed(client)
        with client.app.state.storage.session() as session:
            seed = session.get(DocumentChunkModel, "chunk-a")
            assert seed is not None
            seed.text = "parser groupalpha evidence_00"
            seed.char_count = len(seed.text)
            for index in range(1, 24):
                group = ["groupalpha", "groupbeta", "groupgamma"][index // 8]
                text = f"parser {group} evidence_{index:02}"
                session.add(
                    DocumentChunkModel(
                        id=f"chunk-{index:02}",
                        document_id="document-a",
                        workspace_id="workspace-a",
                        chunk_index=index,
                        text=text,
                        char_count=len(text),
                        content_hash=f"hash-{index}",
                        metadata_json=json.dumps({"pages": [index + 1], "parent_key": "all"}),
                        created_at=seed.created_at,
                        updated_at=seed.updated_at,
                    )
                )
            session.commit()
        conversation = client.post(
            "/api/v1/conversations", json={"workspace_id": "workspace-a"}
        ).json()["id"]
        response = client.post(
            f"/api/v1/conversations/{conversation}/messages/stream",
            json={"query": "parser", "mode": "knowledge_only", "retrieval_strategy": "strong"},
        )
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        completed = next(item for item in events if item["type"] == "completed")
        assert len(prompts) == 1
        for ordinal in range(9, 25):
            assert f"[S{ordinal}] document=" in prompts[0]
        for index in range(24):
            assert f"evidence_{index:02}" in prompts[0]
        assert [item["ordinal"] for item in completed["message"]["citations"]] == [9, 24]
