from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from nexus_core.knowledge.repository import DocumentChunkRepository
from nexus_core.knowledge.vector_index import VectorSearchHit
from nexus_core.retrieval.context import assemble_context
from nexus_core.retrieval.evaluation import evaluate_retrieval_case, summarize_benchmark
from nexus_core.retrieval.fusion import reciprocal_rank_fusion
from nexus_core.retrieval.lexical import build_fts_query, search_lexical
from nexus_core.retrieval.schemas import (
    ContextBundle,
    GoldenQueryCase,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalTrace,
    RetrievedChunk,
)
from nexus_core.retrieval.service import RetrievalService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    WorkspaceModel,
)


class FakeEmbedder:
    async def embed(self, model_id: str, query: str) -> list[float]:
        assert model_id == "embedding-model"
        assert query
        return [0.1, 0.2, 0.3]


class FakeVectorIndex:
    def __init__(self, hits: list[VectorSearchHit]) -> None:
        self.hits = hits

    async def ready(self) -> bool:
        return True

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        del name, dimensions

    async def upsert(self, name: str, points: list[object]) -> None:
        del name, points

    async def delete_document(self, name: str, document_id: str) -> None:
        del name, document_id

    async def search(
        self,
        name: str,
        vector: list[float],
        *,
        workspace_id: str,
        limit: int,
    ) -> list[VectorSearchHit]:
        assert name == "nexus_chunks_embedding-model"
        assert vector == [0.1, 0.2, 0.3]
        assert workspace_id == "workspace-a"
        return self.hits[:limit]


def _now() -> datetime:
    return datetime.now(UTC)


def _seed_ready_document(
    storage: StorageRuntime,
    *,
    workspace_id: str = "workspace-a",
    document_id: str = "document-a",
) -> list[DocumentChunkModel]:
    now = _now()
    with storage.session() as session:
        if session.get(WorkspaceModel, workspace_id) is None:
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
        if session.get(ModelProviderModel, "provider") is None:
            session.add(
                ModelProviderModel(
                    id="provider",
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
                    id="embedding-model",
                    provider_id="provider",
                    model_key="embedding-model",
                    display_name="Embedding",
                    can_generate=False,
                    can_stream=False,
                    can_embed=True,
                    can_tools=False,
                    can_structured_output=False,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.flush()
        session.add(
            DocumentModel(
                id=document_id,
                workspace_id=workspace_id,
                title="Retrieval",
                original_filename="retrieval.md",
                media_type="text/markdown",
                content_hash=f"hash-{document_id}",
                file_size=100,
                status="ready",
                chunk_count=3,
                embedding_model_id="embedding-model",
                qdrant_collection="nexus_chunks_embedding-model",
                embedding_dimensions=3,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.flush()
        chunks = [
            DocumentChunkModel(
                id=f"{document_id}-chunk-{index}",
                document_id=document_id,
                workspace_id=workspace_id,
                chunk_index=index,
                text=text,
                content_hash=f"chunk-hash-{document_id}-{index}",
                char_count=len(text),
                metadata_json=json.dumps(
                    {
                        "element_ids": [f"e{index}"],
                        "pages": [1],
                        "heading_path": ["Retrieval"],
                        "parent_key": "section:e0",
                    }
                ),
                created_at=now,
                updated_at=now,
            )
            for index, text in enumerate(
                [
                    "混合检索 combines dense embeddings with lexical evidence.",
                    "DOCUMENT_ENGINE_FAILED is an exact error identifier used by ingestion.",
                    "RRF fuses independently ranked dense and BM25 result lists.",
                ]
            )
        ]
        session.add_all(chunks)
        session.commit()
        return chunks


def test_rrf_rewards_candidates_seen_by_both_channels() -> None:
    fused = reciprocal_rank_fusion(
        {
            "dense": ["a", "b", "c"],
            "lexical": ["b", "d", "a"],
        }
    )
    assert fused[0].chunk_id == "b"
    assert fused[0].ranks == {"dense": 2, "lexical": 1}
    assert {item.chunk_id for item in fused} == {"a", "b", "c", "d"}


def test_trigram_query_builder_supports_identifiers_and_chinese() -> None:
    expression = build_fts_query("为什么使用 DOCUMENT_ENGINE_FAILED 进行错误分类")
    assert expression is not None
    assert '"DOCUMENT_ENGINE_FAILED"' in expression
    assert '"为什么"' in expression


def test_fts5_index_is_backfilled_and_workspace_scoped(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "nexus.db")
    try:
        storage.initialize()
        _seed_ready_document(storage)
        _seed_ready_document(
            storage,
            workspace_id="workspace-b",
            document_id="document-b",
        )
        with storage.session() as session:
            hits = search_lexical(
                session,
                workspace_id="workspace-a",
                query="DOCUMENT_ENGINE_FAILED",
                limit=10,
            )
        assert [hit.chunk_id for hit in hits] == ["document-a-chunk-1"]
        chinese_hits = search_lexical(
            session,
            workspace_id="workspace-a",
            query="混合检索",
            limit=10,
        )
        assert [hit.chunk_id for hit in chinese_hits] == ["document-a-chunk-0"]
    finally:
        storage.close()


def test_context_assembly_expands_only_neighbors_in_same_parent(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "nexus.db")
    try:
        storage.initialize()
        chunks = _seed_ready_document(storage)
        with storage.session() as session:
            repository = DocumentChunkRepository(session)
            hit = RetrievedChunk(
                chunk_id=chunks[1].id,
                document_id=chunks[1].document_id,
                workspace_id=chunks[1].workspace_id,
                chunk_index=1,
                text=chunks[1].text,
                char_count=chunks[1].char_count,
                fusion_score=1.0,
                rerank_score=1.0,
                final_rank=1,
            )
            bundle = assemble_context(repository, [hit], neighbor_window=1, max_chars=5000)
        assert len(bundle.passages) == 1
        assert bundle.passages[0].chunk_ids == [chunk.id for chunk in chunks]
        assert "混合检索" in bundle.passages[0].text
        assert "RRF fuses" in bundle.passages[0].text
    finally:
        storage.close()


def test_hybrid_retrieval_fuses_dense_and_lexical_hits(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "nexus.db")
    try:
        storage.initialize()
        chunks = _seed_ready_document(storage)
        vector = FakeVectorIndex(
            [
                VectorSearchHit(id=chunks[0].id, score=0.91, payload={}),
                VectorSearchHit(id=chunks[1].id, score=0.82, payload={}),
            ]
        )
        with storage.session() as session:
            service = RetrievalService(
                session,
                embedder=FakeEmbedder(),
                vector_index=vector,
            )
            result = asyncio.run(
                service.retrieve(
                    RetrievalRequest(
                        workspace_id="workspace-a",
                        query="DOCUMENT_ENGINE_FAILED",
                        top_k=3,
                    )
                )
            )
        assert result.hits[0].chunk_id == chunks[1].id
        assert result.hits[0].dense_rank == 2
        assert result.hits[0].lexical_rank == 1
        assert result.trace.dense_candidates == 2
        assert result.trace.lexical_candidates == 1
        assert result.trace.strategy_id == "hybrid-rrf-v1"
    finally:
        storage.close()


def test_retrieval_metrics_cover_recall_mrr_ndcg_and_context_precision() -> None:
    case = GoldenQueryCase(id="q1", query="where", relevant_chunk_ids=["relevant"])
    response = RetrievalResponse(
        query="where",
        workspace_id="workspace-a",
        hits=[
            RetrievedChunk(
                chunk_id="noise",
                document_id="doc",
                workspace_id="workspace-a",
                chunk_index=0,
                text="noise",
                char_count=5,
                fusion_score=1.0,
                rerank_score=1.0,
                final_rank=1,
            ),
            RetrievedChunk(
                chunk_id="relevant",
                document_id="doc",
                workspace_id="workspace-a",
                chunk_index=1,
                text="answer",
                char_count=6,
                fusion_score=0.9,
                rerank_score=0.9,
                final_rank=2,
            ),
        ],
        context=ContextBundle(
            passages=[],
            total_chars=0,
        ),
        trace=RetrievalTrace(
            strategy_id="hybrid-rrf-v1",
            reranker_id="identity-v1",
            dense_candidates=2,
            lexical_candidates=1,
            fused_candidates=2,
            final_candidates=2,
            dense_ms=0,
            lexical_ms=0,
            fusion_ms=0,
            rerank_ms=0,
            context_ms=0,
            total_ms=0,
        ),
    )
    metrics = evaluate_retrieval_case(case, response)
    summary = summarize_benchmark([metrics])
    assert metrics.recall_at_1 == 0.0
    assert metrics.recall_at_3 == 1.0
    assert metrics.reciprocal_rank == 0.5
    assert metrics.ndcg_at_5 > 0.0
    assert summary.recall_at_5 == 1.0
    assert summary.gate_pass is True
