from __future__ import annotations

from fastapi import APIRouter, Query, status
from nexus_core.evaluation.schemas import (
    EvalCompareRequest,
    EvalComparison,
    EvalDatasetSummaryRead,
    EvalRunCreate,
    EvalRunDetailRead,
    EvalRunRead,
    EvalRunResult,
    FeedbackCandidateCreate,
    FeedbackCandidateRead,
    FeedbackCandidateReview,
)

from nexus_api.dependencies import EvaluationServiceDependency

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


@router.get("/datasets", response_model=list[EvalDatasetSummaryRead])
def list_evaluation_datasets(service: EvaluationServiceDependency) -> list[EvalDatasetSummaryRead]:
    return service.list_datasets()


@router.get("/runs", response_model=list[EvalRunRead])
def list_evaluation_runs(
    service: EvaluationServiceDependency,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[EvalRunRead]:
    return service.list_runs(limit=limit)


@router.get("/runs/{run_id}", response_model=EvalRunDetailRead)
def get_evaluation_run(
    run_id: str,
    service: EvaluationServiceDependency,
) -> EvalRunDetailRead:
    return service.get_run(run_id)


@router.post("/runs", response_model=EvalRunResult, status_code=status.HTTP_201_CREATED)
async def run_evaluation(
    payload: EvalRunCreate,
    service: EvaluationServiceDependency,
) -> EvalRunResult:
    return await service.run(payload)


@router.post("/compare", response_model=EvalComparison)
def compare_evaluation_runs(
    payload: EvalCompareRequest,
    service: EvaluationServiceDependency,
) -> EvalComparison:
    return service.compare(payload.baseline_run_id, payload.candidate_run_id)


@router.get("/feedback", response_model=list[FeedbackCandidateRead])
def list_feedback_candidates(
    service: EvaluationServiceDependency,
    workspace_id: str = Query(min_length=1),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[FeedbackCandidateRead]:
    return service.list_feedback(workspace_id, limit=limit)


@router.post(
    "/feedback",
    response_model=FeedbackCandidateRead,
    status_code=status.HTTP_201_CREATED,
)
def create_feedback_candidate(
    payload: FeedbackCandidateCreate,
    service: EvaluationServiceDependency,
) -> FeedbackCandidateRead:
    return service.create_feedback(payload)


@router.post("/feedback/{candidate_id}/review", response_model=FeedbackCandidateRead)
def review_feedback_candidate(
    candidate_id: str,
    payload: FeedbackCandidateReview,
    service: EvaluationServiceDependency,
    workspace_id: str = Query(min_length=1),
) -> FeedbackCandidateRead:
    return service.review_feedback(candidate_id, payload, workspace_id=workspace_id)
