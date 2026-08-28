from __future__ import annotations

from typing import Protocol

from nexus_core.retrieval.schemas import RetrievedChunk


class Reranker(Protocol):
    reranker_id: str

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
    ) -> list[RetrievedChunk]: ...


class IdentityReranker:
    """Deterministic S5A baseline and stable adapter seam for later cross-encoder/API rerankers."""

    reranker_id = "identity-v1"

    async def rerank(self, query: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        del query
        return [
            candidate.model_copy(
                update={"rerank_score": candidate.fusion_score, "final_rank": rank}
            )
            for rank, candidate in enumerate(candidates, start=1)
        ]
