from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from nexus_core.action.contracts import ToolContract, ToolInvocationContext
from nexus_core.action.execution import ToolExecutionService
from nexus_core.action.registry import ToolRegistry
from nexus_core.action.schemas import ToolIdempotencyMode, ToolRisk
from nexus_core.errors import ApiError
from nexus_core.model_gateway.errors import ModelGatewayError
from nexus_core.model_gateway.gateway import ModelGateway, ProviderTarget
from nexus_core.paths import AppPaths
from nexus_core.retrieval.schemas import RetrievalRequest
from nexus_core.retrieval.service import RetrievalService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import DocumentChunkModel, DocumentModel, WorkspaceModel
from pydantic import BaseModel


class _NeverEmbed:
    async def embed(self, model_id: str, query: str) -> list[float]:
        raise AssertionError(f"dense embed should not run: {model_id=} {query=}")


class _ToolInput(BaseModel):
    value: str


class _ToolOutput(BaseModel):
    value: str


class _SlowReadHandler:
    async def invoke(
        self,
        payload: BaseModel,
        context: ToolInvocationContext,
    ) -> BaseModel:
        del context
        await asyncio.sleep(2.0)
        return _ToolOutput(value=str(payload.model_dump()["value"]))


def _seed_lexical_document(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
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
            DocumentModel(
                id="document-a",
                workspace_id="workspace-a",
                title="CJK retrieval",
                original_filename="cjk.md",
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
        text = "混合检索 combines lexical evidence with dense retrieval when available."
        session.add(
            DocumentChunkModel(
                id="chunk-a",
                document_id="document-a",
                workspace_id="workspace-a",
                chunk_index=0,
                text=text,
                content_hash="b" * 64,
                char_count=len(text),
                metadata_json=json.dumps({"heading_path": ["Retrieval"]}),
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_model_timeout_is_normalized_and_retry_is_bounded() -> None:
    async def scenario() -> None:
        calls = 0
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout("synthetic timeout", request=request)

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)

        target = ProviderTarget(
            provider_id="provider",
            provider_type="openai_compatible",
            base_url="https://models.example/v1",
            timeout_seconds=1,
            max_retries=1,
            model_key="model",
            credential=None,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = ModelGateway(client, sleep=fake_sleep, backoff_base_seconds=0.01)
            with pytest.raises(ModelGatewayError) as raised:
                await gateway.generate(
                    target,
                    input_text="timeout",
                    max_output_tokens=16,
                    temperature=0.0,
                )
        assert raised.value.code == "MODEL_TIMEOUT"
        assert calls == 2
        assert sleeps == [0.01]

    asyncio.run(scenario())


def test_qdrant_unavailable_degrades_to_lexical_only(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db.sqlite3")
    storage.initialize()
    _seed_lexical_document(storage)
    try:
        with storage.session() as session:
            response = asyncio.run(
                RetrievalService(
                    session,
                    embedder=_NeverEmbed(),
                    vector_index=None,
                ).retrieve(
                    RetrievalRequest(
                        workspace_id="workspace-a",
                        query="混合检索",
                        top_k=3,
                    )
                )
            )
        assert [hit.chunk_id for hit in response.hits] == ["chunk-a"]
        assert response.trace.dense_candidates == 0
        assert response.trace.lexical_candidates == 1
        assert any("Qdrant is not configured" in item for item in response.trace.warnings)
    finally:
        storage.close()


def test_tool_timeout_is_fail_closed(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db.sqlite3")
    storage.initialize()
    registry = ToolRegistry()
    registry.register(
        ToolContract(
            name="test.slow-read",
            description="Synthetic slow read tool",
            input_model=_ToolInput,
            output_model=_ToolOutput,
            risk=ToolRisk.READ,
            permissions=frozenset(),
            timeout_seconds=1,
            idempotency=ToolIdempotencyMode.READ_ONLY,
            handler=_SlowReadHandler(),
        )
    )
    paths = AppPaths.resolve(tmp_path / "appdata")
    paths.ensure()
    try:
        with storage.session() as session:
            context = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=paths,
                granted_permissions=frozenset(),
            )
            with pytest.raises(ApiError) as raised:
                asyncio.run(
                    ToolExecutionService(registry).execute(
                        "test.slow-read",
                        {"value": "x"},
                        context,
                    )
                )
        assert raised.value.code == "TOOL_TIMEOUT"
        assert raised.value.status_code == 504
    finally:
        storage.close()
