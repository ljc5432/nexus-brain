from __future__ import annotations

import json
from collections.abc import Sequence
from time import perf_counter
from typing import Protocol

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.repository import DocumentChunkRepository, DocumentRepository
from nexus_core.knowledge.vector_index import VectorIndex
from nexus_core.model_gateway.request_guard import is_request_guard_stop
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.model_gateway.service import ModelService
from nexus_core.observability import record_event
from nexus_core.retrieval.context import assemble_context
from nexus_core.retrieval.evaluation import evaluate_retrieval_case, summarize_benchmark
from nexus_core.retrieval.fusion import reciprocal_rank_fusion
from nexus_core.retrieval.lexical import search_lexical
from nexus_core.retrieval.rerank import DeterministicHybridReranker, Reranker
from nexus_core.retrieval.schemas import (
    RetrievalBenchmarkRequest,
    RetrievalBenchmarkResponse,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalTrace,
    RetrievedChunk,
)
from nexus_core.storage.models import (
    DocumentChunkModel,
    ModelProfileModel,
    ModelProviderModel,
    WorkspaceModel,
)

_MAX_EMBEDDING_TARGETS = 3
_BENCHMARK_CANDIDATE_LIMIT = 20


def physical_embedding_request_bound(session: Session, workspace_id: str) -> int:
    """Bound one dense query's provider requests using the same target order as retrieval.

    Document allowlists currently filter hits after embedding all workspace targets.
    Count each selected collection separately, including its provider retry allowance.
    The minimum of one also conservatively budgets lexical-only/empty workspaces.
    """
    targets = DocumentRepository(session).retrieval_targets(workspace_id)[:_MAX_EMBEDDING_TARGETS]
    cost = 0
    for model_id, _collection in targets:
        model = session.get(ModelProfileModel, model_id)
        provider = session.get(ModelProviderModel, model.provider_id) if model is not None else None
        cost += max(0, provider.max_retries) + 1 if provider is not None else 1
    return max(1, cost)


class QueryEmbedder(Protocol):
    async def embed(self, model_id: str, query: str) -> list[float]: ...


class ModelGatewayQueryEmbedder:
    def __init__(self, session: Session, runtime: ModelGatewayRuntime) -> None:
        self.service = ModelService(session, runtime)

    async def embed(self, model_id: str, query: str) -> list[float]:
        result = await self.service.embed(model_id, [query])
        if len(result.vectors) != 1 or not result.vectors[0]:
            raise ApiError(
                code="RETRIEVAL_EMBEDDING_INVALID",
                message="The embedding provider returned an invalid query vector.",
                status_code=502,
            )
        return result.vectors[0]


class RetrievalService:
    def __init__(
        self,
        session: Session,
        *,
        embedder: QueryEmbedder,
        vector_index: VectorIndex | None,
        reranker: Reranker | None = None,
    ) -> None:
        self.session = session
        self.documents = DocumentRepository(session)
        self.chunks = DocumentChunkRepository(session)
        self.embedder = embedder
        self.vector_index = vector_index
        self.reranker = reranker or DeterministicHybridReranker()

    async def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        self._require_workspace(request.workspace_id)
        started = perf_counter()
        warnings: list[str] = []

        dense_started = perf_counter()
        dense_scores: dict[str, float] = {}
        dense_error_code: str | None = None
        if self.vector_index is None:
            warnings.append("Dense retrieval is unavailable because Qdrant is not configured.")
        else:
            targets = self.documents.retrieval_targets(request.workspace_id)
            if len(targets) > _MAX_EMBEDDING_TARGETS:
                warnings.append(
                    "Workspace uses more than three embedding-model generations; "
                    "dense retrieval is limited to the three most recent targets."
                )
                targets = targets[:_MAX_EMBEDDING_TARGETS]
            for model_id, collection in targets:
                try:
                    vector = await self.embedder.embed(model_id, request.query)
                    hits = await self.vector_index.search(
                        collection,
                        vector,
                        workspace_id=request.workspace_id,
                        limit=request.dense_limit,
                    )
                except (ApiError, IngestionError) as error:
                    if is_request_guard_stop(error.code):
                        raise
                    dense_error_code = error.code
                    warnings.append(f"Dense retrieval degraded to lexical-only: {error.code}.")
                    break
                for hit in hits:
                    dense_scores[hit.id] = max(dense_scores.get(hit.id, float("-inf")), hit.score)
        dense_ids = [
            chunk_id
            for chunk_id, _ in sorted(
                dense_scores.items(),
                key=lambda item: (-item[1], item[0]),
            )
        ][: request.dense_limit]
        if request.document_ids is not None:
            allowed_documents = set(request.document_ids)
            scoped_chunks = self.chunks.get_many(dense_ids)
            allowed_chunks = {
                chunk.id for chunk in scoped_chunks if chunk.document_id in allowed_documents
            }
            dense_ids = [chunk_id for chunk_id in dense_ids if chunk_id in allowed_chunks]
            # VectorIndex's current public protocol only supports workspace filtering. Never
            # imply that post-filtering a bounded vector pool exhausts the selected documents.
            if self.vector_index is not None:
                warnings.append("Document scope filters dense candidates after bounded search.")
        dense_ms = _elapsed_ms(dense_started)

        lexical_started = perf_counter()
        lexical_hits = search_lexical(
            self.session,
            workspace_id=request.workspace_id,
            query=request.query,
            limit=request.lexical_limit,
            document_ids=request.document_ids,
        )
        lexical_ids = [item.chunk_id for item in lexical_hits]
        lexical_scores = {item.chunk_id: item.score for item in lexical_hits}
        lexical_ms = _elapsed_ms(lexical_started)

        fusion_started = perf_counter()
        fused = reciprocal_rank_fusion({"dense": dense_ids, "lexical": lexical_ids})
        fusion_ms = _elapsed_ms(fusion_started)

        candidate_models = self.chunks.get_many([item.chunk_id for item in fused])
        model_by_id = {item.id: item for item in candidate_models}
        candidates: list[RetrievedChunk] = []
        for candidate in fused:
            model = model_by_id.get(candidate.chunk_id)
            if model is None:
                continue
            document = self.documents.get(model.document_id)
            if (
                document is None
                or document.workspace_id != request.workspace_id
                or document.status != "ready"
                or document.archived_at is not None
                or (request.document_ids is not None and document.id not in request.document_ids)
            ):
                continue
            metadata = _metadata(model)
            candidates.append(
                RetrievedChunk(
                    chunk_id=model.id,
                    document_id=model.document_id,
                    workspace_id=model.workspace_id,
                    chunk_index=model.chunk_index,
                    text=model.text,
                    char_count=model.char_count,
                    pages=_int_list(metadata.get("pages")),
                    sheets=_str_list(metadata.get("sheets")),
                    cell_ranges=_str_list(metadata.get("cell_ranges")),
                    heading_path=_str_list(metadata.get("heading_path")),
                    element_ids=_str_list(metadata.get("element_ids")),
                    parent_key=_optional_str(metadata.get("parent_key")),
                    dense_score=dense_scores.get(model.id),
                    lexical_score=lexical_scores.get(model.id),
                    dense_rank=candidate.ranks.get("dense"),
                    lexical_rank=candidate.ranks.get("lexical"),
                    fusion_score=candidate.fusion_score,
                    rerank_score=candidate.fusion_score,
                    final_rank=len(candidates) + 1,
                )
            )

        rerank_started = perf_counter()
        reranked = await self.reranker.rerank(request.query, candidates)
        rerank_ms = _elapsed_ms(rerank_started)
        final_hits = [
            hit.model_copy(update={"final_rank": rank})
            for rank, hit in enumerate(reranked[: request.top_k], start=1)
        ]

        context_started = perf_counter()
        context = assemble_context(
            self.chunks,
            final_hits,
            neighbor_window=request.neighbor_window,
            max_chars=request.max_context_chars,
        )
        context_ms = _elapsed_ms(context_started)
        total_ms = _elapsed_ms(started)
        response = RetrievalResponse(
            query=request.query,
            workspace_id=request.workspace_id,
            hits=final_hits,
            context=context,
            trace=RetrievalTrace(
                strategy_id="hybrid-rrf-v1",
                reranker_id=self.reranker.reranker_id,
                requested_top_k=request.top_k,
                dense_candidates=len(dense_ids),
                lexical_candidates=len(lexical_ids),
                fused_candidates=len(fused),
                final_candidates=len(final_hits),
                dense_ms=dense_ms,
                lexical_ms=lexical_ms,
                fusion_ms=fusion_ms,
                rerank_ms=rerank_ms,
                context_ms=context_ms,
                total_ms=total_ms,
                dense_error_code=dense_error_code,
                warnings=warnings,
            ),
        )
        record_event(
            "retrieval.completed",
            component="retrieval",
            status="degraded" if dense_error_code else "ok",
            duration_ms=total_ms,
            metric="retrieval",
            workspace_id=request.workspace_id,
            attributes={
                "query_chars": len(request.query),
                "dense_candidates": len(dense_ids),
                "lexical_candidates": len(lexical_ids),
                "fused_candidates": len(fused),
                "final_candidates": len(final_hits),
                "dense_ms": dense_ms,
                "lexical_ms": lexical_ms,
                "fusion_ms": fusion_ms,
                "rerank_ms": rerank_ms,
                "context_ms": context_ms,
                "dense_error_code": dense_error_code,
            },
        )
        return response

    async def benchmark(
        self,
        request: RetrievalBenchmarkRequest,
    ) -> RetrievalBenchmarkResponse:
        self._require_workspace(request.workspace_id)
        evaluation_top_k = request.evaluation_top_k or request.top_k
        retrieval_top_k = max(5, request.top_k, evaluation_top_k)
        metrics = []
        for case in request.cases:
            result = await self.retrieve(
                RetrievalRequest(
                    workspace_id=request.workspace_id,
                    query=case.query,
                    top_k=retrieval_top_k,
                    dense_limit=_BENCHMARK_CANDIDATE_LIMIT,
                    lexical_limit=_BENCHMARK_CANDIDATE_LIMIT,
                )
            )
            metrics.append(evaluate_retrieval_case(case, result))
        return RetrievalBenchmarkResponse(
            workspace_id=request.workspace_id,
            cases=metrics,
            summary=summarize_benchmark(
                metrics,
                requested_top_k=request.top_k,
                evaluated_top_k=retrieval_top_k,
            ),
        )

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace does not exist.",
                status_code=404,
            )
        return workspace


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))


def _metadata(chunk: DocumentChunkModel) -> dict[str, object]:
    try:
        payload = json.loads(chunk.metadata_json or "{}")
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _str_list(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float))]


def _int_list(value: object) -> list[int]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, int)]


def _optional_str(value: object) -> str | None:
    return str(value) if isinstance(value, (str, int, float)) else None
