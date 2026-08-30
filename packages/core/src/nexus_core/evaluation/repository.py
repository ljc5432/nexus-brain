from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    EvalCaseResultModel,
    EvalMetricResultModel,
    EvalRunModel,
    FeedbackCandidateModel,
    ReleaseGateRunModel,
)


class EvalRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, run: EvalRunModel) -> None:
        self.session.add(run)

    def get(self, run_id: str) -> EvalRunModel | None:
        return self.session.get(EvalRunModel, run_id)

    def list_recent(self, *, limit: int = 50) -> list[EvalRunModel]:
        statement = (
            select(EvalRunModel)
            .order_by(EvalRunModel.created_at.desc(), EvalRunModel.id.desc())
            .limit(limit)
        )
        return list(self.session.scalars(statement))


class EvalCaseResultRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, result: EvalCaseResultModel) -> None:
        self.session.add(result)

    def list_for_run(self, run_id: str) -> list[EvalCaseResultModel]:
        statement = (
            select(EvalCaseResultModel)
            .where(EvalCaseResultModel.eval_run_id == run_id)
            .order_by(EvalCaseResultModel.case_id.asc())
        )
        return list(self.session.scalars(statement))


class EvalMetricResultRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, result: EvalMetricResultModel) -> None:
        self.session.add(result)

    def list_for_run(self, run_id: str, *, scope: str | None = None) -> list[EvalMetricResultModel]:
        statement = select(EvalMetricResultModel).where(EvalMetricResultModel.eval_run_id == run_id)
        if scope is not None:
            statement = statement.where(EvalMetricResultModel.scope == scope)
        statement = statement.order_by(EvalMetricResultModel.metric_key.asc())
        return list(self.session.scalars(statement))


class ReleaseGateRunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, result: ReleaseGateRunModel) -> None:
        self.session.add(result)

    def get_for_eval_run(self, run_id: str) -> ReleaseGateRunModel | None:
        statement = select(ReleaseGateRunModel).where(ReleaseGateRunModel.eval_run_id == run_id)
        return self.session.scalar(statement)


class FeedbackCandidateRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, candidate: FeedbackCandidateModel) -> None:
        self.session.add(candidate)

    def get(self, candidate_id: str) -> FeedbackCandidateModel | None:
        return self.session.get(FeedbackCandidateModel, candidate_id)

    def list_for_workspace(
        self,
        workspace_id: str,
        *,
        limit: int = 100,
    ) -> list[FeedbackCandidateModel]:
        statement = (
            select(FeedbackCandidateModel)
            .where(FeedbackCandidateModel.workspace_id == workspace_id)
            .order_by(FeedbackCandidateModel.created_at.desc(), FeedbackCandidateModel.id.desc())
            .limit(limit)
        )
        return list(self.session.scalars(statement))
