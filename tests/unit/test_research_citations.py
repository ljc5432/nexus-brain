from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from nexus_core.errors import ApiError
from nexus_core.research.citations import ResearchCitationValidator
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
                title="Research Notes",
                original_filename="notes.md",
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
        session.add_all(
            [
                DocumentChunkModel(
                    id="chunk-a",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=0,
                    text="Checkpoint persistence preserves completed work.",
                    content_hash="1" * 64,
                    char_count=51,
                    metadata_json=None,
                    created_at=now,
                    updated_at=now,
                ),
                DocumentChunkModel(
                    id="chunk-b",
                    document_id="document-a",
                    workspace_id="workspace-a",
                    chunk_index=1,
                    text="Workspace isolation constrains retrieval sources.",
                    content_hash="2" * 64,
                    char_count=49,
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
                query="How does the research runtime work?",
                status="running",
                current_step="synthesis.ready",
                pause_requested=False,
                cancel_requested=False,
                generation_model_id=None,
                scope_json=None,
                planning_completed_at=now,
                evidence_completed_at=now,
                ledger_completed_at=now,
                report_requested=True,
                synthesis_completed_at=now,
                report_completed_at=None,
                lock_owner=None,
                locked_at=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=None,
            )
        )
        session.flush()
        session.add_all(
            [
                ResearchEvidenceItemModel(
                    id="evidence-a",
                    run_id="run-a",
                    workspace_id="workspace-a",
                    document_id="document-a",
                    document_title_snapshot="Research Notes",
                    chunk_id="chunk-a",
                    chunk_index=0,
                    page=1,
                    element_id="element-a",
                    parent_key=None,
                    excerpt="Checkpoint persistence preserves completed work.",
                    normalized_fingerprint="a" * 64,
                    source_metadata_json=None,
                    created_at=now,
                ),
                ResearchEvidenceItemModel(
                    id="evidence-b",
                    run_id="run-a",
                    workspace_id="workspace-a",
                    document_id="document-a",
                    document_title_snapshot="Research Notes",
                    chunk_id="chunk-b",
                    chunk_index=1,
                    page=2,
                    element_id="element-b",
                    parent_key=None,
                    excerpt="Workspace isolation constrains retrieval sources.",
                    normalized_fingerprint="b" * 64,
                    source_metadata_json=None,
                    created_at=now,
                ),
            ]
        )
        session.add_all(
            [
                ResearchClaimModel(
                    id="claim-a",
                    run_id="run-a",
                    ordinal=1,
                    claim="Checkpoint persistence preserves completed work.",
                    classification="evidence_backed",
                    created_at=now,
                ),
                ResearchClaimModel(
                    id="claim-b",
                    run_id="run-a",
                    ordinal=2,
                    claim="Workspace isolation constrains retrieval sources.",
                    classification="evidence_backed",
                    created_at=now,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                ResearchClaimEvidenceModel(
                    id="claim-link-a",
                    claim_id="claim-a",
                    evidence_id="evidence-a",
                    relation="support",
                ),
                ResearchClaimEvidenceModel(
                    id="claim-link-b",
                    claim_id="claim-b",
                    evidence_id="evidence-b",
                    relation="support",
                ),
            ]
        )
        session.add(
            ResearchReportModel(
                id="report-a",
                run_id="run-a",
                executive_summary="Durability and isolation are both supported.",
                findings_json=json.dumps(
                    {
                        "schema_version": "research-report-draft-v1",
                        "executive_summary_claim_ids": ["claim-a", "claim-b"],
                        "findings": [
                            {
                                "title": "Durable execution",
                                "synthesis": "Completed work survives through checkpoints.",
                                "claim_ids": ["claim-a"],
                            },
                            {
                                "title": "Workspace isolation",
                                "synthesis": "Retrieval remains constrained to one workspace.",
                                "claim_ids": ["claim-b"],
                            },
                        ],
                        "conflicts_uncertainty_claim_ids": [],
                        "conclusion_claim_ids": ["claim-a", "claim-b"],
                    }
                ),
                conflicts_uncertainty="No material conflict is represented in the ledger.",
                conclusion="The runtime is durable and workspace isolated.",
                report_markdown="",
                citation_validation_json=None,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_citation_validator_renders_only_valid_workspace_sources(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        validator = ResearchCitationValidator(storage=storage)
        first = validator.validate("run-a")
        assert first.source_count == 2
        assert first.cited_claim_count == 2

        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            step = session.scalar(select(ResearchStepModel))
            assert report is not None
            assert report.citation_validation_json is not None
            assert "[S1]" in report.report_markdown
            assert "[S2]" in report.report_markdown
            assert "## Sources" in report.report_markdown
            validation = json.loads(report.citation_validation_json)
            assert validation["status"] == "passed"
            assert validation["validator"] == "workspace-citation-v1"
            assert validation["claim_contract_version"] == "research-report-claims-v3"
            assert validation["validation_scope"] == "provenance_and_structure"
            assert validation["semantic_support"] == "not_assessed"
            assert {source["evidence_id"] for source in validation["sources"]} == {
                "evidence-a",
                "evidence-b",
            }
            assert step is not None
            assert step.step_key == "validate_research_citations"
            assert step.status == "completed"

        second = validator.validate("run-a")
        assert second == first
    finally:
        storage.close()


def test_citation_validator_deduplicates_reused_claims_and_sources(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            assert report is not None
            draft = json.loads(report.findings_json)
            draft["findings"].append(dict(draft["findings"][0]))
            report.findings_json = json.dumps(draft)
            session.commit()

        result = ResearchCitationValidator(storage=storage).validate("run-a")
        assert result.cited_claim_count == 2
        assert result.source_count == 2
        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            assert report is not None
            payload = json.loads(report.findings_json)
            assert len(payload["findings"]) == 3
            assert payload["findings"][0]["citations"] == ["S1"]
            assert payload["findings"][2]["citations"] == ["S1"]
    finally:
        storage.close()


def test_citation_validator_accepts_inference_only_in_uncertainty(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            claim = session.get(ResearchClaimModel, "claim-b")
            report = session.get(ResearchReportModel, "report-a")
            assert claim is not None
            assert report is not None
            claim.classification = "inference"
            draft = json.loads(report.findings_json)
            draft["findings"] = draft["findings"][:1]
            draft["conflicts_uncertainty_claim_ids"] = ["claim-b"]
            report.findings_json = json.dumps(draft)
            session.commit()

        result = ResearchCitationValidator(storage=storage).validate("run-a")
        assert result.cited_claim_count == 2
        assert result.source_count == 2
    finally:
        storage.close()


def test_citation_validator_delivers_all_insufficient_report_without_findings(
    tmp_path: Path,
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            for claim in session.scalars(select(ResearchClaimModel)).all():
                claim.classification = "insufficient_evidence"
            report = session.get(ResearchReportModel, "report-a")
            assert report is not None
            draft = json.loads(report.findings_json)
            draft["findings"] = []
            draft["conflicts_uncertainty_claim_ids"] = ["claim-a", "claim-b"]
            report.findings_json = json.dumps(draft)
            report.executive_summary = "证据不足。当前无法确认正向结论。"
            report.conclusion = "证据不足。需补充资料后再判断。"
            session.commit()
        result = ResearchCitationValidator(storage=storage).validate("run-a")
        assert result.cited_claim_count == 2
        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            assert report is not None
            assert "本报告没有事实发现条目" in report.report_markdown
            assert "不能形成有证据支持的正向结论" in report.report_markdown
            assert json.loads(report.findings_json)["findings"] == []
    finally:
        storage.close()


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        ("unknown", "RESEARCH_REPORT_INVALID_CLAIM_REFERENCE"),
        ("missing_fact", "RESEARCH_REPORT_FINDING_COVERAGE_MISSING"),
        ("summary_only_inference", "RESEARCH_REPORT_INFERENCE_COVERAGE_MISSING"),
        ("insufficient_as_finding", "RESEARCH_REPORT_INSUFFICIENT_AS_FINDING"),
        ("missing_conflict", "RESEARCH_REPORT_CONFLICT_COVERAGE_MISSING"),
        ("duplicate_within_finding", "RESEARCH_REPORT_DRAFT_INVALID"),
        ("model_marker", "RESEARCH_REPORT_MODEL_CITATION_MARKER"),
    ],
)
def test_citation_validator_rechecks_persisted_draft_contract(
    tmp_path: Path,
    mutation: str,
    expected_code: str,
) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            claim = session.get(ResearchClaimModel, "claim-b")
            assert report is not None
            assert claim is not None
            draft = json.loads(report.findings_json)
            if mutation == "unknown":
                draft["conclusion_claim_ids"].append("foreign-claim")
            elif mutation == "missing_fact":
                draft["findings"] = draft["findings"][:1]
                draft["conflicts_uncertainty_claim_ids"] = ["claim-b"]
            elif mutation == "summary_only_inference":
                claim.classification = "inference"
                draft["findings"] = draft["findings"][:1]
            elif mutation == "insufficient_as_finding":
                claim.classification = "insufficient_evidence"
                draft["conflicts_uncertainty_claim_ids"] = ["claim-b"]
            elif mutation == "missing_conflict":
                session.add(
                    ResearchClaimEvidenceModel(
                        id="claim-conflict-a",
                        claim_id="claim-a",
                        evidence_id="evidence-b",
                        relation="conflict",
                    )
                )
            elif mutation == "duplicate_within_finding":
                draft["findings"][0]["claim_ids"].append("claim-a")
            elif mutation == "model_marker":
                report.executive_summary += " [S99]"
            report.findings_json = json.dumps(draft)
            session.commit()

        with pytest.raises(ApiError) as caught:
            ResearchCitationValidator(storage=storage).validate("run-a")
        assert caught.value.code == expected_code
        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            step = session.scalar(select(ResearchStepModel))
            assert report is not None
            assert report.citation_validation_json is None
            assert report.report_markdown == ""
            assert step is not None
            assert step.status == "failed"
            assert step.error_code == expected_code
    finally:
        storage.close()


def test_citation_validator_rejects_cross_workspace_evidence(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            evidence = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert evidence is not None
            evidence.workspace_id = "workspace-b"
            session.commit()

        with pytest.raises(ApiError) as caught:
            ResearchCitationValidator(storage=storage).validate("run-a")
        assert caught.value.code == "RESEARCH_WORKSPACE_ISOLATION_VIOLATION"

        with storage.session() as session:
            report = session.get(ResearchReportModel, "report-a")
            step = session.scalar(select(ResearchStepModel))
            assert report is not None
            assert report.citation_validation_json is None
            assert step is not None
            assert step.status == "failed"
            assert step.error_code == "RESEARCH_WORKSPACE_ISOLATION_VIOLATION"
    finally:
        storage.close()


def test_citation_validator_rejects_foreign_run_evidence_relation(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        now = datetime.now(UTC)
        with storage.session() as session:
            session.add(
                ResearchRunModel(
                    id="run-b",
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    query="Another run",
                    status="pending",
                    current_step=None,
                    pause_requested=False,
                    cancel_requested=False,
                    generation_model_id=None,
                    scope_json=None,
                    planning_completed_at=None,
                    evidence_completed_at=None,
                    ledger_completed_at=None,
                    report_requested=False,
                    synthesis_completed_at=None,
                    report_completed_at=None,
                    lock_owner=None,
                    locked_at=None,
                    error_code=None,
                    created_at=now,
                    started_at=None,
                    updated_at=now,
                    completed_at=None,
                )
            )
            session.flush()
            evidence = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert evidence is not None
            evidence.run_id = "run-b"
            session.commit()

        with pytest.raises(ApiError) as caught:
            ResearchCitationValidator(storage=storage).validate("run-a")
        assert caught.value.code == "RESEARCH_CITATION_INVALID_EVIDENCE_REFERENCE"
    finally:
        storage.close()


def test_citation_validator_rejects_chunk_document_mismatch(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        now = datetime.now(UTC)
        with storage.session() as session:
            session.add(
                DocumentModel(
                    id="document-b",
                    workspace_id="workspace-a",
                    title="Other Notes",
                    original_filename="other.md",
                    media_type="text/markdown",
                    content_hash="c" * 64,
                    file_size=20,
                    status="ready",
                    chunk_count=0,
                    embedding_model_id=None,
                    qdrant_collection=None,
                    embedding_dimensions=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                )
            )
            evidence = session.get(ResearchEvidenceItemModel, "evidence-a")
            assert evidence is not None
            evidence.document_id = "document-b"
            session.commit()

        with pytest.raises(ApiError) as caught:
            ResearchCitationValidator(storage=storage).validate("run-a")
        assert caught.value.code == "RESEARCH_CITATION_SOURCE_INVALID"
    finally:
        storage.close()


def test_citation_validator_rejects_archived_source_document(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "db" / "nexus-brain.db")
    storage.initialize()
    try:
        _seed(storage)
        with storage.session() as session:
            document = session.get(DocumentModel, "document-a")
            assert document is not None
            document.archived_at = datetime.now(UTC)
            session.commit()

        with pytest.raises(ApiError) as caught:
            ResearchCitationValidator(storage=storage).validate("run-a")
        assert caught.value.code == "RESEARCH_CITATION_SOURCE_INVALID"
    finally:
        storage.close()
