from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.retrieval import ResearchRetrievalCoordinator
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    WorkspaceModel,
)
from sqlalchemy import select


def _seed(storage: StorageRuntime) -> None:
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
        session.add_all(
            [
                ConversationModel(
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Research",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                DocumentModel(
                    id="document-a",
                    workspace_id="workspace-a",
                    title="Durability Notes",
                    original_filename="durability.md",
                    media_type="text/markdown",
                    content_hash="d" * 64,
                    file_size=1200,
                    status="ready",
                    chunk_count=1,
                    embedding_model_id=None,
                    qdrant_collection=None,
                    embedding_dimensions=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
            ]
        )
        session.flush()
        text = (
            "Durable checkpoint persistence prevents repeated completed work after worker restart."
        )
        session.add(
            DocumentChunkModel(
                id="chunk-a",
                document_id="document-a",
                workspace_id="workspace-a",
                chunk_index=0,
                text=text,
                content_hash="e" * 64,
                char_count=len(text),
                metadata_json=json.dumps(
                    {
                        "pages": [4],
                        "element_ids": ["element-checkpoint"],
                        "heading_path": ["Durability"],
                    }
                ),
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ResearchRunModel(
                id="run-a",
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How does durable research avoid repeated work?",
                status="running",
                current_step="retrieve",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id=None,
                scope_json=None,
                planning_completed_at=now,
                evidence_completed_at=None,
                lock_owner="worker-test",
                locked_at=now,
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
                    question="What does the named document say about durability?",
                    purpose="Find checkpoint evidence.",
                    retrieval_query=(
                        "durable checkpoint persistence repeated completed work worker restart"
                    ),
                    status="pending",
                    retrieval_trace_json=None,
                    created_at=now,
                    updated_at=now,
                ),
                ResearchSubQuestionModel(
                    id="sq-2",
                    run_id="run-a",
                    ordinal=2,
                    question="What evidence explains restart behavior?",
                    purpose="Find retry evidence.",
                    retrieval_query="checkpoint persistence repeated completed work restart",
                    status="pending",
                    retrieval_trace_json=None,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()


def test_subquestion_retrieval_reuses_s5a_and_deduplicates_canonical_evidence(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        runtime = ModelGatewayRuntime()
        coordinator = ResearchRetrievalCoordinator(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
        )
        try:
            first = await coordinator.retrieve_sub_question(
                run_id="run-a",
                sub_question_id="sq-1",
            )
            second = await coordinator.retrieve_sub_question(
                run_id="run-a",
                sub_question_id="sq-2",
            )
            assert first.hit_count == 1
            assert second.hit_count == 1
            assert first.created_count == 1
            assert second.created_count == 0
            assert first.evidence_ids == second.evidence_ids

            with storage.session() as session:
                questions = list(
                    session.scalars(
                        select(ResearchSubQuestionModel)
                        .where(ResearchSubQuestionModel.run_id == "run-a")
                        .order_by(ResearchSubQuestionModel.ordinal.asc())
                    )
                )
                assert all(question.status == "completed" for question in questions)
                for question in questions:
                    trace = json.loads(question.retrieval_trace_json or "{}")
                    assert trace["top_k"] == 5
                    assert trace["retrieval_query"] == question.retrieval_query
                    assert trace["hit_ids"] == ["chunk-a"]
                    assert trace["trace"]["strategy_id"] == "hybrid-rrf-v1"

                evidence = list(session.scalars(select(ResearchEvidenceItemModel)))
                links = list(session.scalars(select(ResearchEvidenceLinkModel)))
                steps = list(session.scalars(select(ResearchStepModel)))
                assert len(evidence) == 1
                assert len(links) == 2
                assert evidence[0].page == 4
                assert evidence[0].element_id == "element-checkpoint"
                assert len(steps) == 2
                assert all(step.status == "completed" for step in steps)
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
