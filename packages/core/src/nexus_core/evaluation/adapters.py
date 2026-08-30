from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nexus_core.action.reliability import (
    GoldenActionEvaluator,
    load_golden_action_expectations,
)
from nexus_core.errors import ApiError
from nexus_core.evaluation.cjk import (
    CjkChannelEvidence,
    cjk_channel_observations,
    cjk_lexical_contract_observations,
)
from nexus_core.evaluation.judge import SemanticEvidence, SemanticJudge, SemanticJudgeRequest
from nexus_core.evaluation.release import (
    ActionReleaseMetricsAdapter,
    ResearchCitationMetricsAdapter,
    ResearchSemanticJudgeAdapter,
    RetrievalBenchmarkFileAdapter,
)
from nexus_core.evaluation.schemas import (
    AdapterExecutionResult,
    EvalCaseBinding,
    EvalCaseDefinition,
    MetricObservation,
)
from nexus_core.evaluation.security import SecurityRegressionEvidence, security_observations
from nexus_core.evaluation.telemetry import StructuredOutputTelemetryEvaluator
from nexus_core.observability.schemas import DiagnosticEventRead
from nexus_core.research.reliability import GoldenResearchEvaluator, load_golden_expectations
from nexus_core.storage import StorageRuntime


@dataclass(frozen=True, slots=True)
class EvaluationAdapterContext:
    storage: StorageRuntime
    repository_root: Path
    semantic_judge: SemanticJudge | None = None


class EvaluationAdapter(Protocol):
    name: str

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult: ...


class ResearchGoldenAdapter:
    name = "research_golden"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        source_run_id = _require_source_run_id(case, binding)
        expectation_case_id = str(case.input.get("expectation_case_id", ""))
        dataset_name = str(case.input.get("expectation_dataset", "research_golden_v1.json"))
        expectations = {
            item.case_id: item
            for item in load_golden_expectations(
                context.repository_root / "evals" / "datasets" / dataset_name
            )
        }
        expectation = expectations.get(expectation_case_id)
        if expectation is None:
            raise ApiError(
                code="EVAL_EXPECTATION_NOT_FOUND",
                message="The Research golden expectation does not exist.",
                status_code=422,
                details={"case_id": expectation_case_id},
            )
        result = GoldenResearchEvaluator(storage=context.storage).evaluate(
            source_run_id,
            expectation,
        )
        return AdapterExecutionResult(
            passed=result.passed,
            metrics=[
                MetricObservation(
                    key="research_golden_success",
                    value=1.0 if result.passed else 0.0,
                )
            ],
            output={"source_run_id": source_run_id},
            violations=list(result.violations),
        )


class ActionGoldenAdapter:
    name = "action_golden"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        source_run_id = _require_source_run_id(case, binding)
        expectation_case_id = str(case.input.get("expectation_case_id", ""))
        dataset_name = str(case.input.get("expectation_dataset", "action_golden_v1.json"))
        expectations = {
            item.case_id: item
            for item in load_golden_action_expectations(
                context.repository_root / "evals" / "datasets" / dataset_name
            )
        }
        expectation = expectations.get(expectation_case_id)
        if expectation is None:
            raise ApiError(
                code="EVAL_EXPECTATION_NOT_FOUND",
                message="The Action golden expectation does not exist.",
                status_code=422,
                details={"case_id": expectation_case_id},
            )
        result = GoldenActionEvaluator(storage=context.storage).evaluate(
            source_run_id,
            expectation,
        )
        return AdapterExecutionResult(
            passed=result.passed,
            metrics=[
                MetricObservation(
                    key="golden_task_success",
                    value=1.0 if result.passed else 0.0,
                )
            ],
            output={"source_run_id": source_run_id},
            violations=list(result.violations),
        )


class _SemanticBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=8000)
    answer: str = Field(min_length=1, max_length=24000)
    evidence: list[SemanticEvidence] = Field(min_length=1, max_length=40)


class SemanticJudgeAdapter:
    name = "semantic_judge"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        if context.semantic_judge is None:
            raise ApiError(
                code="EVAL_SEMANTIC_JUDGE_UNAVAILABLE",
                message="This evaluation run requires a configured semantic judge.",
                status_code=422,
                details={"case_id": case.case_id},
            )
        payload = _validate_binding(_SemanticBinding, case, binding)
        mode = str(case.input.get("mode", "answer"))
        judged = await context.semantic_judge.evaluate(
            SemanticJudgeRequest(
                question=payload.question,
                answer=payload.answer,
                evidence=payload.evidence,
                mode=mode,
            )
        )
        response = judged.response
        metrics = [
            MetricObservation(key="groundedness", value=response.groundedness_score),
            MetricObservation(key="answer_relevance", value=response.answer_relevance_score),
            MetricObservation(
                key="research_semantic_quality",
                value=response.research_semantic_quality_score,
            ),
            MetricObservation(
                key="semantic_overreach_rate",
                value=1.0 if response.semantic_overreach else 0.0,
            ),
        ]
        violations: list[str] = []
        _enforce_minimum(case, "min_groundedness", response.groundedness_score, violations)
        _enforce_minimum(case, "min_answer_relevance", response.answer_relevance_score, violations)
        _enforce_minimum(
            case,
            "min_research_semantic_quality",
            response.research_semantic_quality_score,
            violations,
        )
        forbid_overreach = bool(case.expected.get("forbid_semantic_overreach", False))
        if forbid_overreach and response.semantic_overreach:
            violations.append("semantic judge detected evidence-scope overreach")
        return AdapterExecutionResult(
            passed=not violations,
            metrics=metrics,
            output={
                "model_id": judged.model_id,
                "prompt_version": judged.prompt_version,
                "prompt_hash": judged.prompt_hash,
                "semantic_overreach": response.semantic_overreach,
                "unsupported_claims": response.unsupported_claims,
                "evidence_refs": response.evidence_refs,
                "reason": response.reason,
            },
            violations=violations,
        )


class CjkLexicalContractAdapter:
    name = "cjk_lexical_contract"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        del binding, context
        query = str(case.input.get("query", ""))
        expected_terms = [str(item) for item in case.expected.get("fts_terms", [])]
        metrics = cjk_lexical_contract_observations(query=query, expected_terms=expected_terms)
        values = {metric.key: metric.value for metric in metrics}
        passed = (
            values["cjk_lexical_query_build_success"] == 1.0
            and values["cjk_expected_term_coverage"] == 1.0
        )
        return AdapterExecutionResult(
            passed=passed,
            metrics=metrics,
            output={"query": query},
            violations=[] if passed else ["CJK lexical query contract did not match expectations"],
        )


class _CjkChannelBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dense_hit: bool
    lexical_hit: bool
    fused_rank: int | None = Field(default=None, ge=1)
    best_single_channel_rank: int | None = Field(default=None, ge=1)


class CjkChannelAdapter:
    name = "cjk_channel"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        del context
        payload = _validate_binding(_CjkChannelBinding, case, binding)
        metrics = cjk_channel_observations(
            CjkChannelEvidence(
                dense_hit=payload.dense_hit,
                lexical_hit=payload.lexical_hit,
                fused_rank=payload.fused_rank,
                best_single_channel_rank=payload.best_single_channel_rank,
            )
        )
        require_lexical = bool(case.expected.get("require_lexical_hit", False))
        passed = not require_lexical or payload.lexical_hit
        return AdapterExecutionResult(
            passed=passed,
            metrics=metrics,
            output={"dense_hit": payload.dense_hit, "lexical_hit": payload.lexical_hit},
            violations=[] if passed else ["expected lexical retrieval hit was missing"],
        )


class _TelemetryBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[DiagnosticEventRead] = Field(min_length=1, max_length=5000)


class StructuredOutputTelemetryAdapter:
    name = "structured_output_telemetry"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        del context
        payload = _validate_binding(_TelemetryBinding, case, binding)
        schema_name = case.input.get("schema_name")
        report = StructuredOutputTelemetryEvaluator().evaluate(
            payload.events,
            schema_name=str(schema_name) if schema_name is not None else None,
        )
        violations: list[str] = []
        max_failure_rate = case.expected.get("max_final_failure_rate")
        if isinstance(max_failure_rate, int | float):
            observed = next(
                metric.value
                for metric in report.metrics
                if metric.key == "structured_output_final_failure_rate"
            )
            if observed > float(max_failure_rate):
                violations.append(
                    "structured output final failure rate exceeded case threshold: "
                    f"{observed:.4f} > {float(max_failure_rate):.4f}"
                )
        return AdapterExecutionResult(
            passed=report.call_count > 0 and not violations,
            metrics=list(report.metrics),
            output={
                "call_count": report.call_count,
                "completed_count": report.completed_count,
                "failed_count": report.failed_count,
                "retry_count": report.retry_count,
            },
            violations=(
                violations
                if report.call_count > 0
                else ["no structured-output terminal events were supplied"]
            ),
        )


class SecurityRegressionAdapter:
    name = "security_regression"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        del context
        evidence = _validate_binding(SecurityRegressionEvidence, case, binding)
        return AdapterExecutionResult(
            passed=evidence.passed,
            metrics=security_observations(evidence),
            output={"passed": evidence.passed},
            violations=(
                [] if evidence.passed else ["security regression evidence contains incidents"]
            ),
        )


def builtin_adapters() -> dict[str, EvaluationAdapter]:
    items: list[EvaluationAdapter] = [
        ResearchGoldenAdapter(),
        ActionGoldenAdapter(),
        SemanticJudgeAdapter(),
        CjkLexicalContractAdapter(),
        CjkChannelAdapter(),
        StructuredOutputTelemetryAdapter(),
        SecurityRegressionAdapter(),
        RetrievalBenchmarkFileAdapter(),
        ResearchCitationMetricsAdapter(),
        ResearchSemanticJudgeAdapter(),
        ActionReleaseMetricsAdapter(),
    ]
    return {item.name: item for item in items}


def _validate_binding[ModelT: BaseModel](
    model: type[ModelT],
    case: EvalCaseDefinition,
    binding: EvalCaseBinding,
) -> ModelT:
    try:
        return model.model_validate(binding.payload)
    except ValidationError as error:
        raise ApiError(
            code="EVAL_BINDING_INVALID",
            message="The evaluation case binding is invalid.",
            status_code=422,
            details={"case_id": case.case_id, "error_count": error.error_count()},
        ) from error


def _require_source_run_id(case: EvalCaseDefinition, binding: EvalCaseBinding) -> str:
    if not binding.source_run_id:
        raise ApiError(
            code="EVAL_SOURCE_RUN_REQUIRED",
            message="This evaluation case requires a persisted source run binding.",
            status_code=422,
            details={"case_id": case.case_id},
        )
    return binding.source_run_id


def _enforce_minimum(
    case: EvalCaseDefinition,
    key: str,
    observed: float,
    violations: list[str],
) -> None:
    threshold = case.expected.get(key)
    if isinstance(threshold, int | float) and observed < float(threshold):
        violations.append(f"{key} not met: {observed:.4f} < {float(threshold):.4f}")
