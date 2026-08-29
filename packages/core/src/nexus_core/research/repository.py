from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    ResearchClaimEvidenceModel,
    ResearchClaimModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchReportModel,
    ResearchRunModel,
    ResearchStepModel,
    ResearchSubQuestionModel,
)


class ResearchRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, run_id: str) -> ResearchRunModel | None:
        return self.session.get(ResearchRunModel, run_id)

    def list_for_workspace(self, workspace_id: str, *, limit: int = 50) -> list[ResearchRunModel]:
        statement = (
            select(ResearchRunModel)
            .where(ResearchRunModel.workspace_id == workspace_id)
            .order_by(ResearchRunModel.updated_at.desc(), ResearchRunModel.created_at.desc())
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def add(self, run: ResearchRunModel) -> None:
        self.session.add(run)

    def claim_next_for_execution(self, *, worker_id: str, now: datetime) -> ResearchRunModel | None:
        """Atomically claim one unfinished S8 run without holding a DB transaction over I/O."""

        candidate_id = self.session.scalar(
            select(ResearchRunModel.id)
            .where(
                ResearchRunModel.status == "pending",
                or_(
                    ResearchRunModel.ledger_completed_at.is_(None),
                    and_(
                        ResearchRunModel.report_requested.is_(True),
                        ResearchRunModel.report_completed_at.is_(None),
                    ),
                ),
                ResearchRunModel.pause_requested.is_(False),
                ResearchRunModel.cancel_requested.is_(False),
            )
            .order_by(ResearchRunModel.created_at.asc(), ResearchRunModel.id.asc())
            .limit(1)
        )
        if candidate_id is None:
            return None

        result = cast(
            CursorResult[Any],
            self.session.execute(
                update(ResearchRunModel)
                .where(
                    ResearchRunModel.id == candidate_id,
                    ResearchRunModel.status == "pending",
                    or_(
                        ResearchRunModel.ledger_completed_at.is_(None),
                        and_(
                            ResearchRunModel.report_requested.is_(True),
                            ResearchRunModel.report_completed_at.is_(None),
                        ),
                    ),
                    ResearchRunModel.pause_requested.is_(False),
                    ResearchRunModel.cancel_requested.is_(False),
                )
                .values(
                    status="running",
                    lock_owner=worker_id,
                    locked_at=now,
                    started_at=func.coalesce(ResearchRunModel.started_at, now),
                    updated_at=now,
                    error_code=None,
                )
            ),
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None

        run = self.session.get(ResearchRunModel, candidate_id)
        if run is None:
            self.session.rollback()
            return None
        self.session.commit()
        return run

    def claim_next_for_planning(self, *, worker_id: str, now: datetime) -> ResearchRunModel | None:
        """Claim only an unplanned run; retained for planning-specific maintenance callers."""

        candidate_id = self.session.scalar(
            select(ResearchRunModel.id)
            .where(
                ResearchRunModel.status == "pending",
                ResearchRunModel.planning_completed_at.is_(None),
                ResearchRunModel.pause_requested.is_(False),
                ResearchRunModel.cancel_requested.is_(False),
            )
            .order_by(ResearchRunModel.created_at.asc(), ResearchRunModel.id.asc())
            .limit(1)
        )
        if candidate_id is None:
            return None
        result = cast(
            CursorResult[Any],
            self.session.execute(
                update(ResearchRunModel)
                .where(
                    ResearchRunModel.id == candidate_id,
                    ResearchRunModel.status == "pending",
                    ResearchRunModel.planning_completed_at.is_(None),
                    ResearchRunModel.pause_requested.is_(False),
                    ResearchRunModel.cancel_requested.is_(False),
                )
                .values(
                    status="running",
                    lock_owner=worker_id,
                    locked_at=now,
                    started_at=func.coalesce(ResearchRunModel.started_at, now),
                    updated_at=now,
                    error_code=None,
                )
            ),
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None
        run = self.session.get(ResearchRunModel, candidate_id)
        if run is None:
            self.session.rollback()
            return None
        self.session.commit()
        return run

    def running_unfinished(self) -> list[ResearchRunModel]:
        statement = select(ResearchRunModel).where(
            ResearchRunModel.status == "running",
            or_(
                ResearchRunModel.ledger_completed_at.is_(None),
                and_(
                    ResearchRunModel.report_requested.is_(True),
                    ResearchRunModel.report_completed_at.is_(None),
                ),
            ),
        )
        return list(self.session.scalars(statement))

    def running_unplanned(self) -> list[ResearchRunModel]:
        """Backward-compatible view for older planning-specific tests."""

        statement = select(ResearchRunModel).where(
            ResearchRunModel.status == "running",
            ResearchRunModel.planning_completed_at.is_(None),
        )
        return list(self.session.scalars(statement))

    def cancel_unfinished_children(self, run_id: str, *, now: datetime) -> None:
        """Terminally cancel unfinished run-local work without touching completed artifacts."""

        self.session.execute(
            update(ResearchStepModel)
            .where(
                ResearchStepModel.run_id == run_id,
                ResearchStepModel.status.in_(("pending", "running")),
            )
            .values(
                status="cancelled",
                completed_at=func.coalesce(ResearchStepModel.completed_at, now),
                error_code=None,
            )
        )
        self.session.execute(
            update(ResearchSubQuestionModel)
            .where(
                ResearchSubQuestionModel.run_id == run_id,
                ResearchSubQuestionModel.status.in_(("pending", "running")),
            )
            .values(status="cancelled", updated_at=now)
        )


class ResearchStepRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_run(self, run_id: str) -> list[ResearchStepModel]:
        statement = (
            select(ResearchStepModel)
            .where(ResearchStepModel.run_id == run_id)
            .order_by(ResearchStepModel.started_at.asc(), ResearchStepModel.id.asc())
        )
        return list(self.session.scalars(statement))

    def latest_for_key(self, run_id: str, step_key: str) -> ResearchStepModel | None:
        statement = (
            select(ResearchStepModel)
            .where(
                ResearchStepModel.run_id == run_id,
                ResearchStepModel.step_key == step_key,
            )
            .order_by(ResearchStepModel.attempt_no.desc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def next_attempt_no(self, run_id: str, step_key: str) -> int:
        latest = self.latest_for_key(run_id, step_key)
        return 1 if latest is None else latest.attempt_no + 1

    def add(self, step: ResearchStepModel) -> None:
        self.session.add(step)


class ResearchSubQuestionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, sub_question_id: str) -> ResearchSubQuestionModel | None:
        return self.session.get(ResearchSubQuestionModel, sub_question_id)

    def list_for_run(self, run_id: str) -> list[ResearchSubQuestionModel]:
        statement = (
            select(ResearchSubQuestionModel)
            .where(ResearchSubQuestionModel.run_id == run_id)
            .order_by(ResearchSubQuestionModel.ordinal.asc())
        )
        return list(self.session.scalars(statement))

    def next_pending(self, run_id: str) -> ResearchSubQuestionModel | None:
        statement = (
            select(ResearchSubQuestionModel)
            .where(
                ResearchSubQuestionModel.run_id == run_id,
                ResearchSubQuestionModel.status == "pending",
            )
            .order_by(ResearchSubQuestionModel.ordinal.asc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def running_for_run(self, run_id: str) -> list[ResearchSubQuestionModel]:
        statement = select(ResearchSubQuestionModel).where(
            ResearchSubQuestionModel.run_id == run_id,
            ResearchSubQuestionModel.status == "running",
        )
        return list(self.session.scalars(statement))

    def add_all(self, questions: list[ResearchSubQuestionModel]) -> None:
        self.session.add_all(questions)

    def delete_for_run(self, run_id: str) -> None:
        self.session.execute(
            delete(ResearchSubQuestionModel).where(ResearchSubQuestionModel.run_id == run_id)
        )


class ResearchEvidenceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_run(self, run_id: str) -> list[ResearchEvidenceItemModel]:
        statement = (
            select(ResearchEvidenceItemModel)
            .where(ResearchEvidenceItemModel.run_id == run_id)
            .order_by(
                ResearchEvidenceItemModel.created_at.asc(),
                ResearchEvidenceItemModel.id.asc(),
            )
        )
        return list(self.session.scalars(statement))

    def list_for_document(self, run_id: str, document_id: str) -> list[ResearchEvidenceItemModel]:
        statement = (
            select(ResearchEvidenceItemModel)
            .where(
                ResearchEvidenceItemModel.run_id == run_id,
                ResearchEvidenceItemModel.document_id == document_id,
            )
            .order_by(ResearchEvidenceItemModel.created_at.asc())
        )
        return list(self.session.scalars(statement))

    def get_by_chunk(self, run_id: str, chunk_id: str) -> ResearchEvidenceItemModel | None:
        statement = select(ResearchEvidenceItemModel).where(
            ResearchEvidenceItemModel.run_id == run_id,
            ResearchEvidenceItemModel.chunk_id == chunk_id,
        )
        return self.session.scalar(statement)

    def get_by_fingerprint(
        self, run_id: str, document_id: str, fingerprint: str
    ) -> ResearchEvidenceItemModel | None:
        statement = (
            select(ResearchEvidenceItemModel)
            .where(
                ResearchEvidenceItemModel.run_id == run_id,
                ResearchEvidenceItemModel.document_id == document_id,
                ResearchEvidenceItemModel.normalized_fingerprint == fingerprint,
            )
            .order_by(ResearchEvidenceItemModel.created_at.asc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def links_for_run(self, run_id: str) -> list[ResearchEvidenceLinkModel]:
        statement = (
            select(ResearchEvidenceLinkModel)
            .join(
                ResearchEvidenceItemModel,
                ResearchEvidenceItemModel.id == ResearchEvidenceLinkModel.evidence_id,
            )
            .where(ResearchEvidenceItemModel.run_id == run_id)
            .order_by(ResearchEvidenceLinkModel.id.asc())
        )
        return list(self.session.scalars(statement))

    def links_for_sub_question(self, sub_question_id: str) -> list[ResearchEvidenceLinkModel]:
        statement = (
            select(ResearchEvidenceLinkModel)
            .where(ResearchEvidenceLinkModel.sub_question_id == sub_question_id)
            .order_by(
                ResearchEvidenceLinkModel.final_rank.asc(),
                ResearchEvidenceLinkModel.id.asc(),
            )
        )
        return list(self.session.scalars(statement))

    def get_link(self, sub_question_id: str, evidence_id: str) -> ResearchEvidenceLinkModel | None:
        statement = select(ResearchEvidenceLinkModel).where(
            ResearchEvidenceLinkModel.sub_question_id == sub_question_id,
            ResearchEvidenceLinkModel.evidence_id == evidence_id,
        )
        return self.session.scalar(statement)

    def add_evidence(self, evidence: ResearchEvidenceItemModel) -> None:
        self.session.add(evidence)

    def add_link(self, link: ResearchEvidenceLinkModel) -> None:
        self.session.add(link)

    def add_all(
        self,
        evidence: list[ResearchEvidenceItemModel],
        links: list[ResearchEvidenceLinkModel],
    ) -> None:
        self.session.add_all(evidence)
        self.session.add_all(links)


class ResearchClaimRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_run(self, run_id: str) -> list[ResearchClaimModel]:
        statement = (
            select(ResearchClaimModel)
            .where(ResearchClaimModel.run_id == run_id)
            .order_by(ResearchClaimModel.ordinal.asc())
        )
        return list(self.session.scalars(statement))

    def evidence_for_claims(self, claim_ids: list[str]) -> list[ResearchClaimEvidenceModel]:
        if not claim_ids:
            return []
        statement = (
            select(ResearchClaimEvidenceModel)
            .where(ResearchClaimEvidenceModel.claim_id.in_(claim_ids))
            .order_by(ResearchClaimEvidenceModel.id.asc())
        )
        return list(self.session.scalars(statement))

    def add_all(
        self,
        claims: list[ResearchClaimModel],
        evidence_links: list[ResearchClaimEvidenceModel],
    ) -> None:
        self.session.add_all(claims)
        self.session.flush()
        self.session.add_all(evidence_links)


class ResearchReportRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_for_run(self, run_id: str) -> ResearchReportModel | None:
        statement = select(ResearchReportModel).where(ResearchReportModel.run_id == run_id)
        return self.session.scalar(statement)

    def add(self, report: ResearchReportModel) -> None:
        self.session.add(report)
