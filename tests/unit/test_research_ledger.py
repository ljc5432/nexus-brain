from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.ledger import ResearchLedgerCoordinator
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentModel,
    ModelProfileModel,
    ModelProviderModel,
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchRunModel,
    ResearchStepModel,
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
                ModelProviderModel(
                    id="provider-a",
                    name="Provider A",
                    name_key="provider a",
                    provider_type="openai_compatible",
                    base_url="https://models.example/v1",
                    timeout_seconds=30,
                    max_retries=0,
                    requires_credential=False,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
            ]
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
                ModelProfileModel(
                    id="structured-model",
                    provider_id="provider-a",
                    model_key="structured-model",
                    display_name="Structured Model",
                    can_generate=True,
                    can_stream=False,
                    can_embed=False,
                    can_tools=False,
                    can_structured_output=True,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
                DocumentModel(
                    id="document-a",
                    workspace_id="workspace-a",
                    title="Research Notes",
                    original_filename="research.md",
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
                ),
            ]
        )
        session.flush()
        texts = [
            "Durable checkpoints preserve completed work across worker restarts.",
            "Workspace isolation constrains retrieval and source access to one workspace.",
        ]
        session.add_all(
            [
                DocumentChunkModel(
                    id=f"chunk-{index}",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=index,
                    text=text,
                    content_hash=str(index + 1) * 64,
                    char_count=len(text),
                    metadata_json=None,
                    created_at=now,
                    updated_at=now,
                )
                for index, text in enumerate(texts)
            ]
        )
        session.add(
            ResearchRunModel(
                id="run-a",
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How should durable workspace-isolated research work?",
                status="running",
                current_step="evidence.ready",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id="structured-model",
                scope_json=None,
                planning_completed_at=now,
                evidence_completed_at=now,
                ledger_completed_at=None,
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
                    question="How are durable checkpoints implemented?",
                    purpose="Find durability evidence.",
                    status="completed",
                    retrieval_trace_json="{}",
                    created_at=now,
                    updated_at=now,
                ),
                ResearchSubQuestionModel(
                    id="sq-2",
                    run_id="run-a",
                    ordinal=2,
                    question="How is workspace isolation enforced?",
                    purpose="Find isolation evidence.",
                    status="completed",
                    retrieval_trace_json="{}",
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()
        session.add_all(
            [
                ResearchEvidenceItemModel(
                    id="evidence-a",
                    run_id="run-a",
                    workspace_id="workspace-a",
                    document_id="document-a",
                    document_title_snapshot="Research Notes",
                    chunk_id="chunk-0",
                    chunk_index=0,
                    page=1,
                    element_id="element-0",
                    parent_key="section:durability",
                    excerpt=texts[0],
                    normalized_fingerprint="d" * 64,
                    source_metadata_json=None,
                    created_at=now,
                ),
                ResearchEvidenceItemModel(
                    id="evidence-b",
                    run_id="run-a",
                    workspace_id="workspace-a",
                    document_id="document-a",
                    document_title_snapshot="Research Notes",
                    chunk_id="chunk-1",
                    chunk_index=1,
                    page=2,
                    element_id="element-1",
                    parent_key="section:isolation",
                    excerpt=texts[1],
                    normalized_fingerprint="e" * 64,
                    source_metadata_json=None,
                    created_at=now,
                ),
            ]
        )
        session.commit()


def test_ledger_persists_claim_relations_and_is_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            payload = json.loads(request.content)
            assert "research_evidence_ledger" in payload["messages"][0]["content"]
            assert payload["max_tokens"] == 8192
            content = json.dumps(
                {
                    "claims": [
                        {
                            "claim": "Durable checkpoints preserve completed work.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": ["evidence-a"],
                            "conflicting_evidence_ids": ["evidence-b"],
                        },
                        {
                            "claim": "Workspace isolation should remain explicit at access time.",
                            "classification": "inference",
                            "supporting_evidence_ids": ["evidence-b"],
                            "conflicting_evidence_ids": [],
                        },
                        {
                            "claim": "The evidence does not establish cross-workspace behavior.",
                            "classification": "insufficient_evidence",
                            "supporting_evidence_ids": [],
                            "conflicting_evidence_ids": [],
                        },
                    ]
                }
            )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        coordinator = ResearchLedgerCoordinator(storage=storage, model_runtime=runtime)
        try:
            first = await coordinator.build("run-a")
            assert first.claim_count == 3
            assert first.support_link_count == 2
            assert first.conflict_link_count == 1

            with storage.session() as session:
                claims = list(
                    session.scalars(
                        select(ResearchClaimModel).order_by(ResearchClaimModel.ordinal.asc())
                    )
                )
                links = list(session.scalars(select(ResearchClaimEvidenceModel)))
                steps = list(session.scalars(select(ResearchStepModel)))
                assert [claim.classification for claim in claims] == [
                    "evidence_backed",
                    "inference",
                    "insufficient_evidence",
                ]
                assert {link.evidence_id for link in links} == {"evidence-a", "evidence-b"}
                assert {link.relation for link in links} == {"support", "conflict"}
                assert len(steps) == 1
                assert steps[0].step_key == "build_evidence_ledger"
                assert steps[0].status == "completed"

            with storage.session() as session:
                run = session.get(ResearchRunModel, "run-a")
                assert run is not None
                run.ledger_completed_at = datetime.now(UTC)
                session.commit()

            second = await coordinator.build("run-a")
            assert second.claim_ids == first.claim_ids
            assert calls == 1
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_ledger_rejects_evidence_ids_outside_the_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)

        def handler(request: httpx.Request) -> httpx.Response:
            content = json.dumps(
                {
                    "claims": [
                        {
                            "claim": "An unsupported claim.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": ["foreign-evidence"],
                            "conflicting_evidence_ids": [],
                        }
                    ]
                }
            )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            with pytest.raises(ApiError) as caught:
                await ResearchLedgerCoordinator(
                    storage=storage,
                    model_runtime=runtime,
                ).build("run-a")
            assert caught.value.code == "RESEARCH_LEDGER_INVALID_EVIDENCE_REFERENCE"

            with storage.session() as session:
                assert list(session.scalars(select(ResearchClaimModel))) == []
                step = session.scalar(select(ResearchStepModel))
                assert step is not None
                assert step.status == "failed"
                assert step.error_code == "RESEARCH_LEDGER_INVALID_EVIDENCE_REFERENCE"
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


def test_ledger_marks_no_retrieved_evidence_as_insufficient_without_model_call(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        with storage.session() as session:
            session.query(ResearchEvidenceItemModel).delete()
            session.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("No-evidence ledger fallback must not call the model.")

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            result = await ResearchLedgerCoordinator(
                storage=storage,
                model_runtime=runtime,
            ).build("run-a")
            assert result.claim_count == 1
            assert result.support_link_count == 0
            assert result.conflict_link_count == 0

            with storage.session() as session:
                claim = session.scalar(select(ResearchClaimModel))
                step = session.scalar(select(ResearchStepModel))
                assert claim is not None
                assert claim.classification == "insufficient_evidence"
                assert step is not None
                metadata = json.loads(step.metadata_json or "{}")
                assert metadata["fallback_reason"] == "NO_WORKSPACE_EVIDENCE"
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
