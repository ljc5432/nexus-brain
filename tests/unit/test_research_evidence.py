from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from nexus_core.errors import ApiError
from nexus_core.research.evidence import ResearchEvidenceNormalizer, evidence_fingerprint
from nexus_core.retrieval.schemas import RetrievedChunk
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchRunModel,
    ResearchSubQuestionModel,
    WorkspaceModel,
)
from sqlalchemy import select


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        session.add_all(
            [
                WorkspaceModel(
                    id="workspace-a",
                    name="Workspace A",
                    name_key="workspace a",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                WorkspaceModel(
                    id="workspace-b",
                    name="Workspace B",
                    name_key="workspace b",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.flush()
        session.add(
            ConversationModel(
                id="conversation-a",
                workspace_id="workspace-a",
                title="Research",
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.add(
            DocumentModel(
                id="document-a",
                workspace_id="workspace-a",
                title="Architecture Notes",
                original_filename="architecture.md",
                media_type="text/markdown",
                content_hash="a" * 64,
                file_size=1000,
                status="ready",
                chunk_count=2,
                embedding_model_id=None,
                qdrant_collection=None,
                embedding_dimensions=None,
                created_at=now,
                updated_at=now,
                archived_at=None,
            )
        )
        session.flush()
        text = "Durable checkpoints preserve completed graph work across worker restarts."
        session.add_all(
            [
                DocumentChunkModel(
                    id="chunk-a",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=0,
                    text=text,
                    content_hash="b" * 64,
                    char_count=len(text),
                    metadata_json=None,
                    created_at=now,
                    updated_at=now,
                ),
                DocumentChunkModel(
                    id="chunk-b",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=1,
                    text=text,
                    content_hash="c" * 64,
                    char_count=len(text),
                    metadata_json=None,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.add(
            ResearchRunModel(
                id="run-a",
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How should durable research work?",
                status="running",
                current_step="retrieve",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id=None,
                scope_json=None,
                planning_completed_at=now,
                evidence_completed_at=None,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=None,
            )
        )
        session.add_all(
            [
                ResearchSubQuestionModel(
                    id="sq-1",
                    run_id="run-a",
                    ordinal=1,
                    question="What state is durable?",
                    purpose="Find checkpoint evidence.",
                    status="pending",
                    retrieval_trace_json=None,
                    created_at=now,
                    updated_at=now,
                ),
                ResearchSubQuestionModel(
                    id="sq-2",
                    run_id="run-a",
                    ordinal=2,
                    question="How are retries deduplicated?",
                    purpose="Find idempotency evidence.",
                    status="pending",
                    retrieval_trace_json=None,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()


def _hit(chunk_id: str, chunk_index: int, *, workspace_id: str = "workspace-a") -> RetrievedChunk:
    text = "Durable checkpoints preserve completed graph work across worker restarts."
    return RetrievedChunk(
        chunk_id=chunk_id,
        document_id="document-a",
        workspace_id=workspace_id,
        chunk_index=chunk_index,
        text=text,
        char_count=len(text),
        pages=[2 + chunk_index],
        element_ids=["element-checkpoint"],
        parent_key="section:durability",
        fusion_score=0.8,
        rerank_score=0.8,
        final_rank=1,
    )


def test_evidence_normalization_reuses_same_chunk_and_fingerprint(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            normalizer = ResearchEvidenceNormalizer(session)
            first = normalizer.ingest_hits(
                run_id="run-a",
                sub_question_id="sq-1",
                hits=[_hit("chunk-a", 0)],
            )
            second = normalizer.ingest_hits(
                run_id="run-a",
                sub_question_id="sq-2",
                hits=[_hit("chunk-a", 0), _hit("chunk-b", 1)],
            )
            session.commit()

            assert first.created_count == 1
            assert second.created_count == 0
            assert second.reused_count == 2
            assert second.merged_count == 1
            assert first.evidence_ids == second.evidence_ids

            items = list(session.scalars(select(ResearchEvidenceItemModel)))
            links = list(session.scalars(select(ResearchEvidenceLinkModel)))
            assert len(items) == 1
            assert len(links) == 2
            assert items[0].normalized_fingerprint == evidence_fingerprint(items[0].excerpt)
            metadata = json.loads(items[0].source_metadata_json or "{}")
            assert metadata["merged_chunk_ids"] == ["chunk-a", "chunk-b"]
            assert "same_fingerprint" in metadata["dedup_reasons"]
    finally:
        storage.close()


def test_evidence_normalization_rejects_cross_workspace_hit(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            with pytest.raises(ApiError) as caught:
                ResearchEvidenceNormalizer(session).ingest_hits(
                    run_id="run-a",
                    sub_question_id="sq-1",
                    hits=[_hit("chunk-a", 0, workspace_id="workspace-b")],
                )
            assert caught.value.code == "RESEARCH_WORKSPACE_ISOLATION_VIOLATION"
    finally:
        storage.close()
