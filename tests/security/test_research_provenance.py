from __future__ import annotations

from nexus_core.storage.models import (
    ResearchClaimEvidenceModel,
    ResearchEvidenceItemModel,
    ResearchReportModel,
)


def test_claim_evidence_fk_can_only_target_canonical_research_evidence() -> None:
    foreign_keys = {
        key.target_fullname
        for key in ResearchClaimEvidenceModel.__table__.c.evidence_id.foreign_keys
    }
    assert foreign_keys == {"research_evidence_items.id"}


def test_research_evidence_and_report_have_no_memory_provenance_columns() -> None:
    evidence_columns = set(ResearchEvidenceItemModel.__table__.c.keys())
    report_columns = set(ResearchReportModel.__table__.c.keys())
    forbidden = {
        "memory_id",
        "memory_ids",
        "thread_summary_id",
        "thread_summary_ids",
    }
    assert evidence_columns.isdisjoint(forbidden)
    assert report_columns.isdisjoint(forbidden)
