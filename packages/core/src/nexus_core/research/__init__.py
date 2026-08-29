"""Durable ResearchGraph domain contracts and planning services for Nexus-Brain S8."""

from nexus_core.research.citations import ResearchCitationValidator
from nexus_core.research.evidence import ResearchEvidenceNormalizer
from nexus_core.research.ledger import ResearchLedgerCoordinator
from nexus_core.research.planning import ResearchPlanningCoordinator
from nexus_core.research.reliability import (
    GoldenResearchEvaluation,
    GoldenResearchEvaluator,
    GoldenResearchExpectation,
    ResearchIntegrityReport,
    ResearchReliabilityInspector,
    load_golden_expectations,
)
from nexus_core.research.retrieval import ResearchRetrievalCoordinator
from nexus_core.research.schemas import (
    MAX_RESEARCH_CLAIMS,
    MAX_RESEARCH_FINDINGS,
    MAX_RESEARCH_SUB_QUESTIONS,
    ResearchDecompositionOutput,
    ResearchLedgerOutput,
    ResearchReportDraftOutput,
    ResearchRunCreate,
    ResearchRunDetailRead,
    ResearchRunList,
    ResearchRunRead,
    ResearchScopeOutput,
)
from nexus_core.research.service import ResearchService
from nexus_core.research.synthesis import ResearchSynthesisCoordinator

__all__ = [
    "MAX_RESEARCH_CLAIMS",
    "MAX_RESEARCH_FINDINGS",
    "MAX_RESEARCH_SUB_QUESTIONS",
    "GoldenResearchEvaluation",
    "GoldenResearchEvaluator",
    "GoldenResearchExpectation",
    "ResearchCitationValidator",
    "ResearchDecompositionOutput",
    "ResearchEvidenceNormalizer",
    "ResearchIntegrityReport",
    "ResearchLedgerCoordinator",
    "ResearchLedgerOutput",
    "ResearchPlanningCoordinator",
    "ResearchReliabilityInspector",
    "ResearchReportDraftOutput",
    "ResearchRetrievalCoordinator",
    "ResearchRunCreate",
    "ResearchRunDetailRead",
    "ResearchRunList",
    "ResearchRunRead",
    "ResearchScopeOutput",
    "ResearchService",
    "ResearchSynthesisCoordinator",
    "load_golden_expectations",
]
