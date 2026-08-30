"""Versioned evaluation platform for Nexus-Brain S10."""

from nexus_core.evaluation.compare import EvaluationComparator
from nexus_core.evaluation.datasets import EvalDatasetRegistry
from nexus_core.evaluation.gate import G10_CORE_POLICY, ReleaseGateEngine
from nexus_core.evaluation.judge import (
    ModelGatewaySemanticJudge,
    SemanticJudgeEvaluation,
    SemanticJudgeRequest,
    SemanticJudgeResponse,
)
from nexus_core.evaluation.runner import EvaluationRunner
from nexus_core.evaluation.schemas import (
    EvalCaseBinding,
    EvalCaseDefinition,
    EvalDatasetDefinition,
    EvalRunCreate,
    EvalRunDetailRead,
    EvalRunResult,
    FeedbackCandidateCreate,
    FeedbackCandidateRead,
    FeedbackCandidateReview,
    ReleaseGateDecision,
)
from nexus_core.evaluation.service import EvaluationService

__all__ = [
    "G10_CORE_POLICY",
    "EvalCaseBinding",
    "EvalCaseDefinition",
    "EvalDatasetDefinition",
    "EvalDatasetRegistry",
    "EvalRunCreate",
    "EvalRunDetailRead",
    "EvalRunResult",
    "EvaluationComparator",
    "EvaluationRunner",
    "EvaluationService",
    "FeedbackCandidateCreate",
    "FeedbackCandidateRead",
    "FeedbackCandidateReview",
    "ModelGatewaySemanticJudge",
    "ReleaseGateDecision",
    "ReleaseGateEngine",
    "SemanticJudgeEvaluation",
    "SemanticJudgeRequest",
    "SemanticJudgeResponse",
]
