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
from nexus_core.research.ledger_context import build_ledger_context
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


def _seed_neighbor_context(
    storage: StorageRuntime, *, neighbor_parent: str | None = "section:method"
) -> str:
    _seed(storage)
    correction = (
        "The previous formulation describes earlier work. "
        + "The method considers input attributes and graph structure jointly. " * 24
        + "In this work, we avoid explicit graph-based regularization in the loss function."
    )
    with storage.session() as session:
        seed = session.get(ResearchEvidenceItemModel, "evidence-a")
        source = session.get(DocumentChunkModel, "chunk-0")
        neighbor = session.get(DocumentChunkModel, "chunk-1")
        assert seed is not None and source is not None and neighbor is not None
        source.text = "Earlier graph methods use an explicit graph Laplacian regularization term."
        source.char_count = len(source.text)
        source.metadata_json = json.dumps(
            {"parent_key": "section:method", "pages": [1], "element_ids": ["background"]}
        )
        seed.excerpt = source.text
        seed.parent_key = "section:method"
        neighbor.text = correction
        neighbor.char_count = len(correction)
        neighbor.metadata_json = json.dumps(
            {"parent_key": neighbor_parent, "pages": [2], "element_ids": ["correction"]}
        )
        session.query(ResearchEvidenceItemModel).filter_by(id="evidence-b").delete()
        session.add(
            ResearchEvidenceLinkModel(
                id="link-seed",
                sub_question_id="sq-1",
                evidence_id="evidence-a",
                final_rank=1,
                dense_score=0.9,
                lexical_score=None,
                fusion_score=0.9,
                rerank_score=0.9,
            )
        )
        now = datetime.now(UTC)
        session.add(
            DocumentChunkModel(
                id="chunk-2",
                document_id="document-a",
                workspace_id="workspace-a",
                chunk_index=2,
                text="This farther chunk must not become a seed during a ledger retry.",
                content_hash="f" * 64,
                char_count=67,
                metadata_json=neighbor.metadata_json,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
    assert len(correction) > 1200
    return correction


def test_ledger_recovers_addressable_context_without_recursive_expansion(tmp_path: Path) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
        storage.initialize()
        correction = _seed_neighbor_context(storage)
        neighbor_id = ""

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = "\n".join(
                message["content"] for message in json.loads(request.content)["messages"]
            )
            evidence = json.loads(prompt.split("Canonical workspace evidence JSON:\n", 1)[1])
            neighbor = next(item for item in evidence if item["chunk_id"] == "chunk-1")
            assert neighbor["excerpt"] == correction
            assert neighbor["page"] == 2
            assert neighbor["element_id"] == "correction"
            assert neighbor["context_for_evidence_ids"] == ["evidence-a"]
            assert not neighbor["excerpt_truncated"]
            assert {item["chunk_id"] for item in evidence} == {"chunk-0", "chunk-1"}
            content = json.dumps(
                {
                    "claims": [
                        {
                            "claim": "The method avoids explicit graph-based regularization.",
                            "classification": "evidence_backed",
                            "supporting_evidence_ids": [neighbor_id],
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
            coordinator = ResearchLedgerCoordinator(storage=storage, model_runtime=runtime)
            first = coordinator._begin_step("run-a")[3]
            neighbor_id = next(
                item["evidence_id"] for item in first if item["chunk_id"] == "chunk-1"
            )
            second = coordinator._begin_step("run-a")[3]
            assert first == second
            result = await coordinator.build("run-a")
            assert result.support_link_count == 1
            with storage.session() as session:
                items = list(session.scalars(select(ResearchEvidenceItemModel)))
                assert len(items) == 2
                neighbor = session.get(ResearchEvidenceItemModel, neighbor_id)
                assert neighbor is not None and neighbor.chunk_id == "chunk-1"
                assert json.loads(neighbor.source_metadata_json or "{}")["ledger_context_only"]
                link = session.scalar(select(ResearchClaimEvidenceModel))
                assert link is not None and link.evidence_id == neighbor_id
                step = session.scalar(
                    select(ResearchStepModel).where(ResearchStepModel.status == "completed")
                )
                assert step is not None
                assert (
                    json.loads(step.metadata_json or "{}")["context"]["context_neighbor_count"] == 1
                )
        finally:
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("neighbor_parent", [None, "section:unrelated"])
def test_ledger_context_does_not_cross_section_boundaries(
    tmp_path: Path, neighbor_parent: str | None
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_neighbor_context(storage, neighbor_parent=neighbor_parent)
        with storage.session() as session:
            run = session.get(ResearchRunModel, "run-a")
            seed = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert run is not None and seed is not None
            context = build_ledger_context(
                session,
                run=run,
                seeds=[seed],
                links=list(session.scalars(select(ResearchEvidenceLinkModel))),
                max_items=24,
                max_excerpt_chars=4000,
                max_total_chars=36_000,
            )
            assert [item["chunk_id"] for item in context.evidence] == ["chunk-0"]
    finally:
        storage.close()


@pytest.mark.parametrize("budget", ["items", "characters"])
def test_ledger_context_preserves_document_representative_under_budget(
    tmp_path: Path, budget: str
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_neighbor_context(storage)
        with storage.session() as session:
            run = session.get(ResearchRunModel, "run-a")
            seed = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert run is not None and seed is not None
            arguments = dict(
                run=run,
                seeds=[seed],
                links=list(session.scalars(select(ResearchEvidenceLinkModel))),
                max_items=1 if budget == "items" else 24,
                max_excerpt_chars=4000,
                max_total_chars=36_000 if budget == "items" else 200,
            )
            context = build_ledger_context(session, **arguments)
            assert [item["chunk_id"] for item in context.evidence] == ["chunk-0"]
            assert context.evidence[0]["context_complete"] is False
            assert context.evidence[0]["missing_context_chunk_ids"] == ["chunk-1"]
            assert context.metadata["incomplete_context_seed_count"] == 1
            assert len(list(session.scalars(select(ResearchEvidenceItemModel)))) == 1
    finally:
        storage.close()


def test_ledger_context_reports_excerpt_truncation_and_total_chars(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        correction = _seed_neighbor_context(storage)
        with storage.session() as session:
            run = session.get(ResearchRunModel, "run-a")
            seed = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert run is not None and seed is not None
            context = build_ledger_context(
                session,
                run=run,
                seeds=[seed],
                links=list(session.scalars(select(ResearchEvidenceLinkModel))),
                max_items=2,
                max_excerpt_chars=200,
                max_total_chars=400,
            )
            neighbor = next(item for item in context.evidence if item["chunk_id"] == "chunk-1")
            assert neighbor["excerpt"] == correction[:200]
            assert neighbor["excerpt_original_chars"] == len(correction)
            assert neighbor["excerpt_truncated"]
            assert context.metadata["excerpt_chars"] == sum(
                len(item["excerpt"]) for item in context.evidence
            )
            assert context.metadata["excerpt_chars"] <= 400
            assert context.metadata["truncated_evidence_count"] == 1
    finally:
        storage.close()


@pytest.mark.parametrize(
    "invalid_source", ["archived", "not_ready", "seed_workspace", "neighbor_workspace"]
)
def test_ledger_context_rejects_inactive_or_cross_workspace_sources(
    tmp_path: Path, invalid_source: str
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_neighbor_context(storage)
        with storage.session() as session:
            document = session.get(DocumentModel, "document-a")
            assert document is not None
            if invalid_source == "archived":
                document.archived_at = datetime.now(UTC)
            elif invalid_source == "not_ready":
                document.status = "pending"
            else:
                now = datetime.now(UTC)
                session.add(
                    WorkspaceModel(
                        id="another-workspace",
                        name="Another Workspace",
                        name_key="another workspace",
                        description=None,
                        created_at=now,
                        updated_at=now,
                        archived_at=None,
                    )
                )
                session.flush()
                chunk_id = "chunk-0" if invalid_source == "seed_workspace" else "chunk-1"
                chunk = session.get(DocumentChunkModel, chunk_id)
                assert chunk is not None
                chunk.workspace_id = "another-workspace"
            run = session.get(ResearchRunModel, "run-a")
            seed = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert run is not None and seed is not None
            with pytest.raises(ApiError) as caught:
                build_ledger_context(
                    session,
                    run=run,
                    seeds=[seed],
                    links=list(session.scalars(select(ResearchEvidenceLinkModel))),
                    max_items=24,
                    max_excerpt_chars=4000,
                    max_total_chars=36_000,
                )
            assert caught.value.code in {
                "RESEARCH_EVIDENCE_SOURCE_INVALID",
                "RESEARCH_WORKSPACE_ISOLATION_VIOLATION",
            }
    finally:
        storage.close()


def test_ledger_context_reserves_cross_document_seeds_before_expanding(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_neighbor_context(storage)
        now = datetime.now(UTC)
        with storage.session() as session:
            for index in range(8):
                document_id = f"extra-document-{index}"
                session.add(
                    DocumentModel(
                        id=document_id,
                        workspace_id="workspace-a",
                        title=f"Paper {index}",
                        original_filename=f"paper-{index}.md",
                        media_type="text/markdown",
                        content_hash=f"{index + 1:064x}",
                        file_size=1000,
                        status="ready",
                        chunk_count=3,
                        embedding_model_id=None,
                        qdrant_collection=None,
                        embedding_dimensions=None,
                        created_at=now,
                        updated_at=now,
                        archived_at=None,
                    )
                )
                session.flush()
                texts = [
                    "Historical approaches assumed that all nodes share a single representation.",
                    f"Paper {index} instead updates separate representations for observed nodes.",
                    "Missing attributes prevent the earlier update; this distinction matters.",
                ]
                for chunk_index, text in enumerate(texts):
                    session.add(
                        DocumentChunkModel(
                            id=f"extra-chunk-{index}-{chunk_index}",
                            document_id=document_id,
                            workspace_id="workspace-a",
                            chunk_index=chunk_index,
                            text=text,
                            content_hash="b" * 64,
                            char_count=len(text),
                            metadata_json=json.dumps({"parent_key": "section:method"}),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                session.flush()
                evidence_id = f"extra-evidence-{index}"
                session.add(
                    ResearchEvidenceItemModel(
                        id=evidence_id,
                        run_id="run-a",
                        workspace_id="workspace-a",
                        document_id=document_id,
                        document_title_snapshot=f"Paper {index}",
                        chunk_id=f"extra-chunk-{index}-1",
                        chunk_index=1,
                        page=None,
                        element_id=None,
                        parent_key="section:method",
                        excerpt=texts[1],
                        normalized_fingerprint="e" * 64,
                        source_metadata_json=None,
                        created_at=now,
                    )
                )
                session.flush()
                session.add(
                    ResearchEvidenceLinkModel(
                        id=f"extra-link-{index}",
                        sub_question_id="sq-1",
                        evidence_id=evidence_id,
                        final_rank=index + 2,
                        dense_score=None,
                        lexical_score=None,
                        fusion_score=None,
                        rerank_score=None,
                    )
                )
            session.flush()
            run = session.get(ResearchRunModel, "run-a")
            assert run is not None
            seeds = list(session.scalars(select(ResearchEvidenceItemModel)))
            context = build_ledger_context(
                session,
                run=run,
                seeds=seeds,
                links=list(session.scalars(select(ResearchEvidenceLinkModel))),
                max_items=24,
                max_excerpt_chars=4000,
                max_total_chars=36_000,
            )
            assert {item["evidence_id"] for item in context.evidence}.issuperset(
                {seed.id for seed in seeds}
            )
            assert {item["document_id"] for item in context.evidence} == {
                seed.document_id for seed in seeds
            }
            assert len(context.evidence) <= 24
            assert context.metadata["selected_document_count"] == 9
            assert context.metadata["incomplete_context_seed_count"] > 0
            assert context.metadata["excerpt_chars"] <= 36_000
    finally:
        storage.close()


def test_ledger_seed_selection_preserves_documents_beyond_rank_cutoff() -> None:
    evidence_ids = [f"evidence-{index:02d}" for index in range(30)]
    document_ids = dict.fromkeys(evidence_ids, "frequent-document")
    document_ids[evidence_ids[-1]] = "different-document"
    selected = ResearchLedgerCoordinator._select_evidence_ids(
        questions=[],
        links=[],
        all_evidence_ids=evidence_ids,
        document_ids_by_evidence_id=document_ids,
    )
    assert len(selected) == 24
    assert evidence_ids[-1] in selected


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
