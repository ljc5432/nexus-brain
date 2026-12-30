from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from nexus_core.assistant.citations import build_citation_sources
from nexus_core.errors import ApiError
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.schemas import GenerationRead, GenerationRequest, UsageRead
from nexus_core.model_gateway.service import ModelService
from nexus_core.retrieval.lexical import search_lexical
from nexus_core.retrieval.schemas import RetrievalRequest, RetrievalResponse
from nexus_core.retrieval.service import RetrievalService
from nexus_core.retrieval.strong import StrongRetrievalService
from nexus_core.retrieval.strong_schemas import StrongRetrievalRequest
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    WorkspaceModel,
)


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        for workspace_id in ["workspace", "foreign"]:
            session.add(
                WorkspaceModel(
                    id=workspace_id,
                    name=workspace_id,
                    name_key=workspace_id,
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
        session.flush()
        for document_id, workspace_id, texts in [
            (
                "allowed",
                "workspace",
                [
                    "ARC normal context constraints.",
                    "Checkpoint alpha policy training.",
                    "FreeGAD anchors independent of training.",
                ],
            ),
            ("distractor", "workspace", ["alpha alpha alpha policy training " * 30]),
            ("other", "foreign", ["Foreign alpha policy training confidential."]),
        ]:
            session.add(
                DocumentModel(
                    id=document_id,
                    workspace_id=workspace_id,
                    title=f"Notes {document_id}",
                    original_filename=f"{document_id}.md",
                    media_type="text/markdown",
                    content_hash=document_id,
                    file_size=sum(map(len, texts)),
                    status="ready",
                    chunk_count=len(texts),
                    embedding_model_id=None,
                    qdrant_collection=None,
                    embedding_dimensions=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            session.flush()
            for index, text in enumerate(texts):
                session.add(
                    DocumentChunkModel(
                        id=f"{document_id}-{index}",
                        document_id=document_id,
                        workspace_id=workspace_id,
                        chunk_index=index,
                        text=text,
                        content_hash=f"{document_id}-{index}",
                        char_count=len(text),
                        metadata_json=json.dumps(
                            {
                                "parent_key": "section",
                                "pages": [index + 1],
                                "element_ids": [f"element-{index}"],
                            }
                        ),
                        created_at=now,
                        updated_at=now,
                    )
                )
        session.commit()


@pytest.fixture
def storage(tmp_path: Path):
    runtime = StorageRuntime(tmp_path / "nexus.db")
    runtime.initialize()
    _seed(runtime)
    try:
        yield runtime
    finally:
        runtime.close()


def test_scoped_lexical_filter_applies_before_top_k_and_like_fallback(storage) -> None:
    with storage.session() as session:
        hits = search_lexical(
            session, workspace_id="workspace", query="alpha", limit=1, document_ids=["allowed"]
        )
        assert [hit.chunk_id for hit in hits] == ["allowed-1"]
        assert (
            search_lexical(
                session, workspace_id="workspace", query="alpha", limit=1, document_ids=[]
            )
            == []
        )
        # Two-character search uses the LIKE path and must obey the same source boundary.
        hits = search_lexical(
            session, workspace_id="workspace", query="AR", limit=1, document_ids=["allowed"]
        )
        assert [hit.chunk_id for hit in hits] == ["allowed-0"]


def test_given_queries_use_product_retrieval_without_rewrite_and_keep_neighbor_provenance(
    storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_generation(*args, **kwargs):
        raise AssertionError("Explicit queries must not invoke the generation model")

    monkeypatch.setattr(ModelService, "generate", no_generation)

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        actual_queries: list[str] = []

        async def budget(query: str) -> None:
            actual_queries.append(query)

        try:
            with storage.session() as session:
                service = StrongRetrievalService(
                    session, model_runtime=runtime, vector_index=None, before_query=budget
                )
                result = await service.retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        document_ids=["allowed"],
                        queries=["FreeGAD anchors", "unused extra query"],
                        max_queries=2,
                    )
                )
                assert actual_queries == ["alpha policy", "FreeGAD anchors"]
                assert result.trace["retrieval_calls"] == 2
                assert result.trace["rewrite_attempted"] is False
                assert {hit.document_id for hit in result.retrieval.hits} == {"allowed"}
                assert {hit.chunk_id for hit in result.retrieval.hits} == {
                    "allowed-0",
                    "allowed-1",
                    "allowed-2",
                }
                citations = build_citation_sources(session, result.retrieval, max_sources=24)
                assert {
                    (source.chunk_id, source.page, source.element_id) for source in citations
                } == {(f"allowed-{index}", index + 1, f"element-{index}") for index in range(3)}
                assert all(
                    passage.chunk_ids == [passage.primary_chunk_id]
                    for passage in result.retrieval.context.passages
                )
                assert result.trace["selection"]["truncated_chunks"] == 0
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_rewrite_uses_model_service_once_and_invalid_json_keeps_original(
    storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_calls: list[GenerationRequest] = []
    hooks: list[str] = []

    async def generate(self, request: GenerationRequest) -> GenerationRead:
        model_calls.append(request)
        return GenerationRead(text="invalid JSON", usage=UsageRead())

    monkeypatch.setattr(ModelService, "generate", generate)

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()

        async def before(request: GenerationRequest) -> None:
            assert request.model_id == "fake-model"
            hooks.append("reserved")

        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    before_rewrite=before,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        generation_model_id="fake-model",
                    )
                )
                assert hooks == ["reserved"] and len(model_calls) == 1
                assert model_calls[0].max_output_tokens == 768
                assert result.trace["queries"] == ["alpha policy"]
                assert result.trace["rewrite_attempted"] is True
                assert (
                    result.trace["rewrite_warning"]
                    == "invalid_rewrite_json_original_query_retained"
                )
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("document_id", ["other", "nonexistent"])
def test_invalid_document_scope_fails_before_generation_or_budget_reservation(
    storage,
    document_id: str,
) -> None:
    async def forbidden(*args):
        raise AssertionError("Invalid scope must be rejected before external work")

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                with pytest.raises(ApiError) as error:
                    await StrongRetrievalService(
                        session,
                        model_runtime=runtime,
                        vector_index=None,
                        before_rewrite=forbidden,
                        before_query=forbidden,
                    ).retrieve(
                        StrongRetrievalRequest(
                            workspace_id="workspace",
                            query="alpha policy",
                            document_ids=[document_id],
                        )
                    )
                assert error.value.code == "STRONG_RETRIEVAL_SOURCE_OUTSIDE_SCOPE"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_empty_scope_does_no_generation_or_retrieval(storage) -> None:
    async def forbidden(*args):
        raise AssertionError("Empty scope must perform no external work")

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    before_rewrite=forbidden,
                    before_query=forbidden,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        document_ids=[],
                    )
                )
                assert result.retrieval.hits == []
                assert result.trace["retrieval_calls"] == 0
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_durable_budget_hook_failure_stops_before_first_query(storage) -> None:
    async def exhausted(query: str) -> None:
        raise ApiError(
            code="RESEARCH_QUERY_BUDGET_EXHAUSTED", message="No queries left", status_code=409
        )

    class NeverRetrieve:
        async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
            raise AssertionError("Budget must be reserved before search")

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session, pytest.raises(ApiError) as error:
                await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    before_query=exhausted,
                    retrieval_service=NeverRetrieve(),
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        rewrite=False,
                    )
                )
            assert error.value.code == "RESEARCH_QUERY_BUDGET_EXHAUSTED"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_no_ready_documents_skips_rewrite_even_with_rewrite_enabled(storage) -> None:
    with storage.session() as session:
        for document_id in ["allowed", "distractor"]:
            session.get(DocumentModel, document_id).status = "pending"
        session.commit()

    async def forbidden(*args):
        raise AssertionError("No documents must mean no external work")

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    before_rewrite=forbidden,
                    before_query=forbidden,
                ).retrieve(StrongRetrievalRequest(workspace_id="workspace", query="alpha policy"))
                assert result.trace["no_ready_documents"] is True
                assert result.trace["rewrite_attempted"] is False
                assert result.trace["retrieval_calls"] == 0
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_long_research_goal_is_retained_while_only_search_input_is_clipped(storage) -> None:
    goal = "alpha policy " + "research goal " * 500

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query=goal,
                        rewrite=False,
                    )
                )
                assert result.retrieval.query == goal
                assert result.trace["queries"] == [goal[:4000]]
                assert result.trace["retrieval_query_clipped"] is True
                assert result.trace["original_query_characters"] == len(goal)
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_frozen_query_budget_and_real_service_candidate_parameters(
    storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_calls = []

    async def generate(self, request: GenerationRequest) -> GenerationRead:
        model_calls.append(request)
        return GenerationRead(
            text=json.dumps(
                {
                    "queries": [
                        "checkpoint inference",
                        "FreeGAD anchors",
                        "ARC context",
                        "discard extra",
                    ]
                }
            ),
            usage=UsageRead(),
        )

    monkeypatch.setattr(ModelService, "generate", generate)

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        generation_model_id="fake-model",
                    )
                )
                assert len(model_calls) == 1
                assert result.trace["retrieval_calls"] == 4
                assert result.trace["queries"] == [
                    "alpha policy",
                    "checkpoint inference",
                    "FreeGAD anchors",
                    "ARC context",
                ]
                config = result.trace["config"]
                assert (
                    config["per_query_top_k"],
                    config["dense_limit"],
                    config["lexical_limit"],
                ) == (16, 40, 40)
                assert (config["max_sources"], config["max_context_chars"]) == (24, 36000)
                assert {trace["reranker_id"] for trace in result.trace["query_traces"]} == {
                    "candidate-best-channel-v1",
                }
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_forged_retriever_content_cannot_become_citable_evidence(storage) -> None:
    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                service = StrongRetrievalService(session, model_runtime=runtime, vector_index=None)
                clean = service.retriever

                class ForgedRetriever:
                    async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
                        result = await clean.retrieve(request)
                        result.hits[0].text = "forged content that is not present in the database"
                        return result

                service.retriever = ForgedRetriever()
                with pytest.raises(ApiError) as error:
                    await service.retrieve(
                        StrongRetrievalRequest(
                            workspace_id="workspace",
                            query="alpha policy",
                            rewrite=False,
                        )
                    )
                assert error.value.code == "STRONG_RETRIEVAL_INVALID_SOURCE"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_oversized_chunk_is_excluded_instead_of_silently_truncated(storage) -> None:
    with storage.session() as session:
        chunk = session.get(DocumentChunkModel, "allowed-1")
        chunk.text = "alpha " + "oversized evidence " * 200
        chunk.char_count = len(chunk.text)
        session.commit()

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                result = await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha",
                        document_ids=["allowed"],
                        rewrite=False,
                        max_context_chars=1000,
                    )
                )
                assert "allowed-1" not in {hit.chunk_id for hit in result.retrieval.hits}
                assert result.trace["selection"]["context_characters"] <= 1000
                assert result.trace["selection"]["truncated_chunks"] == 0
                assert {item["reason"] for item in result.trace["selection"]["excluded"]} == {
                    "whole_chunk_context_budget",
                }
                for hit in result.retrieval.hits:
                    assert hit.text == session.get(DocumentChunkModel, hit.chunk_id).text
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_oversized_first_hit_does_not_hide_later_complete_evidence(storage) -> None:
    with storage.session() as session:
        for chunk_id, text in [
            ("allowed-0", "alpha compact valid evidence"),
            ("allowed-1", "alpha " + "oversized evidence " * 200),
        ]:
            chunk = session.get(DocumentChunkModel, chunk_id)
            chunk.text = text
            chunk.char_count = len(text)
        session.commit()

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session:
                service = StrongRetrievalService(session, model_runtime=runtime, vector_index=None)
                clean = service.retriever

                class OversizedFirstRetriever:
                    async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
                        result = await clean.retrieve(request)
                        result.hits.sort(key=lambda hit: hit.chunk_id != "allowed-1")
                        assert result.hits[0].chunk_id == "allowed-1"
                        return result

                service.retriever = OversizedFirstRetriever()
                result = await service.retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha",
                        document_ids=["allowed"],
                        rewrite=False,
                        neighbor_window=0,
                        max_context_chars=1000,
                    )
                )
                assert [hit.chunk_id for hit in result.retrieval.hits] == ["allowed-0"]
                assert result.retrieval.hits[0].text == "alpha compact valid evidence"
                assert result.trace["selection"]["excluded"] == [
                    {"chunk_id": "allowed-1", "reason": "whole_chunk_context_budget"}
                ]
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("metadata", [{"pages": "1"}, {"parent_key": {"invalid": True}}])
def test_corrupt_source_provenance_fails_with_explicit_error(storage, metadata) -> None:
    with storage.session() as session:
        session.get(DocumentChunkModel, "allowed-1").metadata_json = json.dumps(metadata)
        session.commit()

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        try:
            with storage.session() as session, pytest.raises(ApiError) as error:
                await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        document_ids=["allowed"],
                        rewrite=False,
                    )
                )
            assert error.value.code == "STRONG_RETRIEVAL_INVALID_PROVENANCE"
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "stop_code",
    ["RESEARCH_BUDGET_EXHAUSTED", "RESEARCH_USAGE_UNKNOWN", "RESEARCH_CONTROL_REQUESTED"],
)
def test_embedding_budget_stop_propagates_without_lexical_fallback_or_another_query(
    storage,
    monkeypatch: pytest.MonkeyPatch,
    stop_code: str,
) -> None:
    with storage.session() as session:
        now = datetime.now(UTC)
        session.add(
            ModelProviderModel(
                id="embedding-provider",
                name="Offline embedding",
                name_key="offline-embedding",
                provider_type="openai_compatible",
                base_url="https://example.invalid",
                requires_credential=False,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            ModelProfileModel(
                id="embedding-model",
                provider_id="embedding-provider",
                model_key="offline-model",
                can_embed=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        document = session.get(DocumentModel, "allowed")
        document.embedding_model_id = "embedding-model"
        document.qdrant_collection = "collection"
        session.commit()

    class DeniedEmbedder:
        async def embed(self, model_id: str, query: str) -> list[float]:
            raise ApiError(
                code=stop_code, message="Request guard stopped execution", status_code=409
            )

    class NeverSearch:
        async def search(self, *args, **kwargs):
            raise AssertionError("A rejected embedding must not reach vector search")

    def no_lexical(*args, **kwargs):
        raise AssertionError("Budget/control stops must not become lexical-only success")

    monkeypatch.setattr("nexus_core.retrieval.service.search_lexical", no_lexical)

    async def scenario() -> None:
        runtime = ModelGatewayRuntime()
        queries: list[str] = []

        async def before_query(query: str) -> None:
            queries.append(query)

        try:
            with storage.session() as session, pytest.raises(ApiError) as error:
                await StrongRetrievalService(
                    session,
                    model_runtime=runtime,
                    vector_index=None,
                    before_query=before_query,
                    retrieval_service=RetrievalService(
                        session,
                        embedder=DeniedEmbedder(),
                        vector_index=NeverSearch(),
                    ),
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id="workspace",
                        query="alpha policy",
                        queries=["unused additional search"],
                    )
                )
            assert error.value.code == stop_code
            assert queries == ["alpha policy"]
        finally:
            await runtime.close()

    asyncio.run(scenario())
