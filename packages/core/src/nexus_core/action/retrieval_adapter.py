from __future__ import annotations

from nexus_core.action.schemas import WorkspaceSearchHit, WorkspaceSearchOutput
from nexus_core.retrieval.schemas import RetrievalRequest
from nexus_core.retrieval.service import RetrievalService


class RetrievalWorkspaceSearchBackend:
    """Adapter that keeps ActionGraph search on the already-frozen S5A retrieval path."""

    def __init__(self, retrieval: RetrievalService) -> None:
        self.retrieval = retrieval

    async def search(
        self,
        *,
        workspace_id: str,
        query: str,
        top_k: int,
    ) -> WorkspaceSearchOutput:
        response = await self.retrieval.retrieve(
            RetrievalRequest(workspace_id=workspace_id, query=query, top_k=top_k)
        )
        return WorkspaceSearchOutput(
            workspace_id=response.workspace_id,
            query=response.query,
            hits=[
                WorkspaceSearchHit(
                    chunk_id=hit.chunk_id,
                    document_id=hit.document_id,
                    chunk_index=hit.chunk_index,
                    text=hit.text,
                    final_rank=hit.final_rank,
                    dense_score=hit.dense_score,
                    lexical_score=hit.lexical_score,
                    fusion_score=hit.fusion_score,
                )
                for hit in response.hits
            ],
            warnings=response.trace.warnings,
        )
