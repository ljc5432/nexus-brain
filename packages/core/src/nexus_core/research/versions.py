"""Versioned Research artifacts without changing legacy current-row contracts."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.orm import Session

from nexus_core.research.repository import (
    ResearchClaimRepository,
    ResearchReportRepository,
    ResearchStepRepository,
)
from nexus_core.storage.models import (
    ResearchArtifactVersionModel,
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchRunModel,
    utc_now,
)


def archive_artifact(session: Session, run: ResearchRunModel, kind: str, payload: object) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    key = "build_evidence_ledger" if kind == "ledger" else "synthesize_research_report"
    step = ResearchStepRepository(session).latest_for_key(run.id, key)
    metadata = {} if step is None else json.loads(step.metadata_json or "{}")
    input_hash = metadata.get("input_hash")
    if kind == "assessment" and isinstance(payload, dict):
        input_hash = payload.get("input_hash")
    if not isinstance(input_hash, str):
        input_hash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        payload = {"input_hash_kind": "legacy_artifact_only", "artifact": payload}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    session.add(
        ResearchArtifactVersionModel(
            id=str(uuid4()),
            run_id=run.id,
            kind=kind,
            evidence_revision=run.ledger_revision or run.evidence_revision,
            input_hash=input_hash,
            payload_json=encoded,
            created_at=utc_now(),
        )
    )


def invalidate_derived_artifacts(session: Session, run: ResearchRunModel) -> None:
    """Archive committed outputs before rebuilding against a changed evidence set."""
    repo = ResearchClaimRepository(session)
    claims = repo.list_for_run(run.id)
    ids = [claim.id for claim in claims]
    if claims:
        archive_artifact(
            session,
            run,
            "ledger",
            {
                "claims": [
                    {"id": claim.id, "claim": claim.claim, "classification": claim.classification}
                    for claim in claims
                ],
                "relations": [
                    {
                        "claim_id": link.claim_id,
                        "evidence_id": link.evidence_id,
                        "relation": link.relation,
                    }
                    for link in repo.evidence_for_claims(ids)
                ],
            },
        )
    report = ResearchReportRepository(session).get_for_run(run.id)
    if report is not None:
        archive_artifact(
            session,
            run,
            "report",
            {
                "id": report.id,
                "executive_summary": report.executive_summary,
                "findings_json": report.findings_json,
                "conclusion": report.conclusion,
                "conflicts_uncertainty": report.conflicts_uncertainty,
                "report_markdown": report.report_markdown,
                "citation_validation_json": report.citation_validation_json,
                "semantic_review_json": report.semantic_review_json,
            },
        )
        session.delete(report)
    if ids:
        session.execute(
            delete(ResearchClaimEvidenceModel).where(ResearchClaimEvidenceModel.claim_id.in_(ids))
        )
        session.execute(delete(ResearchClaimModel).where(ResearchClaimModel.run_id == run.id))
    if run.assessment_json:
        archive_artifact(session, run, "assessment", json.loads(run.assessment_json))
    run.ledger_revision = None
    run.assessment_revision = None
    run.assessment_json = None
    run.ledger_completed_at = None
    run.synthesis_completed_at = None
    run.report_completed_at = None
    session.flush()
