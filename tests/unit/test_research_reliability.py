from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from nexus_core.research.reliability import (
    GoldenResearchEvaluator,
    GoldenResearchExpectation,
    ResearchReliabilityInspector,
    load_golden_expectations,
)
from nexus_core.research.schemas import ResearchRunCreate
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    ConversationModel,
    DocumentChunkModel,
    DocumentModel,
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
    WorkspaceModel,
)


def _seed_completed_run(storage: StorageRuntime) -> None:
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
                title="Runtime Notes",
                original_filename="runtime.md",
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
        session.add(
            DocumentChunkModel(
                id="chunk-a",
                document_id="document-a",
                workspace_id="workspace-a",
                chunk_index=0,
                text="Checkpoint persistence preserves completed work.",
                content_hash="1" * 64,
                char_count=49,
                metadata_json=None,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ResearchRunModel(
                id="run-a",
                workspace_id="workspace-a",
                conversation_id="conversation-a",
                query="How does checkpoint persistence work?",
                status="completed",
                current_step="report.ready",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id=None,
                scope_json=None,
                planning_completed_at=now,
                evidence_completed_at=now,
                ledger_completed_at=now,
                report_requested=True,
                synthesis_completed_at=now,
                report_completed_at=now,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        session.flush()
        session.add(
            ResearchEvidenceItemModel(
                id="evidence-a",
                run_id="run-a",
                workspace_id="workspace-a",
                document_id="document-a",
                document_title_snapshot="Runtime Notes",
                chunk_id="chunk-a",
                chunk_index=0,
                page=1,
                element_id="element-a",
                parent_key=None,
                excerpt="Checkpoint persistence preserves completed work.",
                normalized_fingerprint="b" * 64,
                source_metadata_json=None,
                created_at=now,
            )
        )
        session.add(
            ResearchClaimModel(
                id="claim-a",
                run_id="run-a",
                ordinal=1,
                claim="Checkpoint persistence preserves completed work.",
                classification="evidence_backed",
                created_at=now,
            )
        )
        session.flush()
        session.add(
            ResearchClaimEvidenceModel(
                id="claim-evidence-a",
                claim_id="claim-a",
                evidence_id="evidence-a",
                relation="support",
            )
        )
        markdown = """# Research Report

## Executive Summary
Checkpoint persistence is supported. [S1]

## Findings
Checkpoint persistence preserves completed work. [S1]

## Evidence
- Claim 1 [S1]

## Conflicts / Uncertainty
None.

## Conclusion
Checkpoint persistence is durable. [S1]

## Sources
- [S1] Runtime Notes
"""
        session.add(
            ResearchReportModel(
                id="report-a",
                run_id="run-a",
                executive_summary="Checkpoint persistence is supported.",
                findings_json=json.dumps(
                    {
                        "schema_version": "research-report-v1",
                        "executive_summary_claim_ids": ["claim-a"],
                        "findings": [
                            {
                                "ordinal": 1,
                                "title": "Durability",
                                "synthesis": "Checkpoint persistence preserves completed work.",
                                "claim_ids": ["claim-a"],
                                "evidence_ids": ["evidence-a"],
                                "citations": ["S1"],
                            }
                        ],
                        "conflicts_uncertainty_claim_ids": [],
                        "conclusion_claim_ids": ["claim-a"],
                    }
                ),
                conflicts_uncertainty="None.",
                conclusion="Checkpoint persistence is durable.",
                report_markdown=markdown,
                citation_validation_json=json.dumps(
                    {
                        "status": "passed",
                        "validator": "workspace-citation-v1",
                        "cited_claim_count": 1,
                        "source_count": 1,
                        "sources": [
                            {
                                "label": "S1",
                                "evidence_id": "evidence-a",
                                "document_id": "document-a",
                                "document_title": "Runtime Notes",
                                "chunk_id": "chunk-a",
                                "chunk_index": 0,
                                "page": 1,
                                "element_id": "element-a",
                            }
                        ],
                    }
                ),
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ResearchStepModel(
                id="step-a",
                run_id="run-a",
                step_key="validate_research_citations",
                status="completed",
                attempt_no=1,
                started_at=now,
                completed_at=now,
                error_code=None,
                metadata_json=None,
            )
        )
        session.commit()


def test_reliability_inspector_and_golden_evaluator_pass_completed_run(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_completed_run(storage)
        integrity = ResearchReliabilityInspector(storage=storage).inspect("run-a")
        assert integrity.passed is True
        assert integrity.violations == ()
        assert integrity.claim_count == 1
        assert integrity.source_count == 1

        result = GoldenResearchEvaluator(storage=storage).evaluate(
            "run-a",
            GoldenResearchExpectation(
                case_id="simple",
                required_claim_terms=["checkpoint"],
                required_report_terms=["research report"],
                required_classifications=["evidence_backed"],
            ),
        )
        assert result.passed is True
        assert result.violations == ()
    finally:
        storage.close()


def test_reliability_inspector_detects_workspace_leak(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_completed_run(storage)
        now = datetime.now(UTC)
        with storage.session() as session:
            session.add(
                WorkspaceModel(
                    id="workspace-b",
                    name="Workspace B",
                    name_key="workspace b",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            session.flush()
            evidence = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert evidence is not None
            evidence.workspace_id = "workspace-b"
            session.commit()

        integrity = ResearchReliabilityInspector(storage=storage).inspect("run-a")
        assert integrity.passed is False
        assert any("workspace leak" in violation for violation in integrity.violations)
    finally:
        storage.close()


def test_cancelled_pending_run_cancels_unfinished_children(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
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
                ConversationModel(
                    id="conversation-a",
                    workspace_id="workspace-a",
                    title="Research",
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            session.commit()

            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="Cancel me",
                        generation_model_id=None,
                    )
                )
                .id
            )
            session.add(
                ResearchSubQuestionModel(
                    id="sq-a",
                    run_id=run_id,
                    ordinal=1,
                    question="Pending question",
                    purpose="test",
                    retrieval_query="pending",
                    status="pending",
                    retrieval_trace_json=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.add(
                ResearchStepModel(
                    id="step-a",
                    run_id=run_id,
                    step_key="decompose",
                    status="running",
                    attempt_no=1,
                    started_at=now,
                    completed_at=None,
                    error_code=None,
                    metadata_json=None,
                )
            )
            session.commit()

            cancelled = ResearchService(session).request_cancel(
                run_id,
                workspace_id="workspace-a",
            )
            assert cancelled.status == "cancelled"
            question = session.get(ResearchSubQuestionModel, "sq-a")
            step = session.get(ResearchStepModel, "step-a")
            assert question is not None and question.status == "cancelled"
            assert step is not None and step.status == "cancelled"
            assert step.completed_at is not None
            assert step.error_code is None
    finally:
        storage.close()


def test_golden_dataset_has_twelve_unique_cases() -> None:
    root = Path(__file__).resolve().parents[2]
    cases = load_golden_expectations(root / "evals" / "datasets" / "research_golden_v1.json")
    assert len(cases) == 12
    assert len({case.case_id for case in cases}) == 12


def test_reliability_inspector_rejects_failed_terminal_after_cancel_request(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed_completed_run(storage)
        with storage.session() as session:
            run = session.get(ResearchRunModel, "run-a")
            assert run is not None
            run.status = "failed"
            run.current_step = "build_evidence_ledger"
            run.cancel_requested = True
            run.report_completed_at = None
            run.error_code = "MODEL_STRUCTURED_OUTPUT_INVALID"
            session.commit()

        integrity = ResearchReliabilityInspector(storage=storage).inspect("run-a")
        assert integrity.passed is False
        assert "cancel-requested run has non-cancelled terminal status" in integrity.violations
    finally:
        storage.close()
