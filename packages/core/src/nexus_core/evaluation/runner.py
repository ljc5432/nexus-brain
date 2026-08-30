from __future__ import annotations

import asyncio
import time
from pathlib import Path
from uuid import uuid4

from nexus_core.errors import ApiError
from nexus_core.evaluation.adapters import (
    EvaluationAdapter,
    EvaluationAdapterContext,
    builtin_adapters,
)
from nexus_core.evaluation.datasets import EvalDatasetRegistry, canonical_json, dataset_fingerprint
from nexus_core.evaluation.gate import ReleaseGateEngine
from nexus_core.evaluation.judge import SemanticJudge
from nexus_core.evaluation.metrics import aggregate_observations
from nexus_core.evaluation.repository import (
    EvalCaseResultRepository,
    EvalMetricResultRepository,
    EvalRunRepository,
    ReleaseGateRunRepository,
)
from nexus_core.evaluation.schemas import (
    EvalCaseBinding,
    EvalCaseDefinition,
    EvalCaseExecution,
    EvalRunResult,
    EvalRunStatus,
)
from nexus_core.evaluation.snapshots import EvalSubjectSnapshotBuilder
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import (
    EvalCaseResultModel,
    EvalMetricResultModel,
    EvalRunModel,
    ReleaseGateRunModel,
    utc_now,
)


class EvaluationRunner:
    """Bounded deterministic evaluator with case-level error isolation and durable results."""

    def __init__(
        self,
        *,
        storage: StorageRuntime,
        dataset_registry: EvalDatasetRegistry,
        repository_root: Path,
        adapters: dict[str, EvaluationAdapter] | None = None,
        semantic_judge: SemanticJudge | None = None,
        max_concurrency: int = 4,
    ) -> None:
        if max_concurrency < 1 or max_concurrency > 32:
            raise ValueError("max_concurrency must be between 1 and 32")
        self.storage = storage
        self.dataset_registry = dataset_registry
        self.repository_root = repository_root
        self.adapters: dict[str, EvaluationAdapter] = adapters or builtin_adapters()
        self.semantic_judge = semantic_judge
        self.max_concurrency = max_concurrency
        self.gate_engine = ReleaseGateEngine()

    async def run(
        self,
        dataset_id: str,
        *,
        version: str | None = None,
        bindings: dict[str, EvalCaseBinding] | None = None,
        label: str | None = None,
        baseline_run_id: str | None = None,
        code_revision: str = "unknown",
        snapshot_config: dict[str, object] | None = None,
        strict_gate: bool = False,
    ) -> EvalRunResult:
        dataset = self.dataset_registry.get(dataset_id, version=version)
        bindings = bindings or {}
        snapshot, subject_fingerprint = EvalSubjectSnapshotBuilder(storage=self.storage).build(
            dataset,
            code_revision=code_revision,
            config=snapshot_config,
        )
        run_id = str(uuid4())
        now = utc_now()
        with self.storage.session() as session:
            if baseline_run_id is not None:
                baseline = EvalRunRepository(session).get(baseline_run_id)
                if baseline is None:
                    raise ApiError(
                        code="EVAL_BASELINE_NOT_FOUND",
                        message="The baseline evaluation run does not exist.",
                        status_code=404,
                    )
                if (
                    baseline.dataset_id != dataset.dataset_id
                    or baseline.dataset_version != dataset.version
                    or baseline.dataset_fingerprint != dataset_fingerprint(dataset)
                ):
                    raise ApiError(
                        code="EVAL_BASELINE_DATASET_MISMATCH",
                        message="Baseline and candidate must use the exact same dataset snapshot.",
                        status_code=409,
                    )
            run = EvalRunModel(
                id=run_id,
                dataset_id=dataset.dataset_id,
                dataset_version=dataset.version,
                dataset_fingerprint=dataset_fingerprint(dataset),
                label=label,
                baseline_run_id=baseline_run_id,
                status="running",
                subject_snapshot_json=canonical_json(snapshot.model_dump(mode="json")),
                subject_fingerprint=subject_fingerprint,
                aggregate_metrics_json=None,
                error_code=None,
                created_at=now,
                started_at=now,
                updated_at=now,
                completed_at=None,
            )
            EvalRunRepository(session).add(run)
            session.commit()

        semaphore = asyncio.Semaphore(self.max_concurrency)
        context = EvaluationAdapterContext(
            storage=self.storage,
            repository_root=self.repository_root,
            semantic_judge=self.semantic_judge,
        )

        async def execute_case(case: EvalCaseDefinition) -> EvalCaseExecution:
            async with semaphore:
                return await self._execute_case(case, bindings.get(case.case_id), context)

        executions: list[EvalCaseExecution] = list(
            await asyncio.gather(*(execute_case(case) for case in dataset.cases))
        )
        observations = [metric for case in executions for metric in case.metrics]
        aggregates = aggregate_observations(observations)
        gate = self.gate_engine.evaluate(aggregates, strict=strict_gate)
        final_status: EvalRunStatus = (
            "completed_with_errors"
            if any(case.status == "error" for case in executions)
            else "completed"
        )
        completed_at = utc_now()

        with self.storage.session() as session:
            persisted_run = EvalRunRepository(session).get(run_id)
            if persisted_run is None:
                raise RuntimeError("evaluation run disappeared before persistence")
            case_repo = EvalCaseResultRepository(session)
            metric_repo = EvalMetricResultRepository(session)
            for case in executions:
                case_row = EvalCaseResultModel(
                    id=str(uuid4()),
                    eval_run_id=run_id,
                    case_id=case.case_id,
                    subject=case.subject,
                    adapter=case.adapter,
                    status=case.status,
                    source_run_id=case.source_run_id,
                    output_json=canonical_json(case.output),
                    violations_json=canonical_json(case.violations),
                    duration_ms=case.duration_ms,
                    error_code=case.error_code,
                    created_at=completed_at,
                )
                case_repo.add(case_row)
                session.flush()
                for case_metric in case.metrics:
                    metric_repo.add(
                        EvalMetricResultModel(
                            id=str(uuid4()),
                            eval_run_id=run_id,
                            case_result_id=case_row.id,
                            scope=f"case:{case.case_id}",
                            metric_key=case_metric.key,
                            value=case_metric.value,
                            aggregation=case_metric.aggregation,
                            sample_count=1,
                            metadata_json=canonical_json(case_metric.metadata),
                            created_at=completed_at,
                        )
                    )
            for aggregate_metric in aggregates:
                metric_repo.add(
                    EvalMetricResultModel(
                        id=str(uuid4()),
                        eval_run_id=run_id,
                        case_result_id=None,
                        scope="aggregate",
                        metric_key=aggregate_metric.key,
                        value=aggregate_metric.value,
                        aggregation=aggregate_metric.aggregation,
                        sample_count=aggregate_metric.sample_count,
                        metadata_json="{}",
                        created_at=completed_at,
                    )
                )
            ReleaseGateRunRepository(session).add(
                ReleaseGateRunModel(
                    id=str(uuid4()),
                    eval_run_id=run_id,
                    policy_id=gate.policy_id,
                    status=gate.status,
                    strict=gate.strict,
                    summary_json=canonical_json(gate.model_dump(mode="json")),
                    violations_json=canonical_json(gate.violations),
                    created_at=completed_at,
                )
            )
            persisted_run.status = final_status
            persisted_run.aggregate_metrics_json = canonical_json(
                [item.model_dump(mode="json") for item in aggregates]
            )
            persisted_run.updated_at = completed_at
            persisted_run.completed_at = completed_at
            session.commit()

        return EvalRunResult(
            run_id=run_id,
            dataset_id=dataset.dataset_id,
            dataset_version=dataset.version,
            status=final_status,
            subject_fingerprint=subject_fingerprint,
            cases=executions,
            metrics=aggregates,
            gate=gate,
        )

    async def _execute_case(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding | None,
        context: EvaluationAdapterContext,
    ) -> EvalCaseExecution:
        started = time.perf_counter()
        adapter = self.adapters.get(case.adapter)
        if adapter is None:
            return _error_execution(
                case,
                binding,
                started,
                "EVAL_ADAPTER_NOT_REGISTERED",
                f"evaluation adapter is not registered: {case.adapter}",
            )
        try:
            result = await adapter.execute(case, binding or EvalCaseBinding(), context)
        except ApiError as error:
            return _error_execution(case, binding, started, error.code, error.message)
        except Exception:
            return _error_execution(
                case,
                binding,
                started,
                "EVAL_CASE_EXECUTION_FAILED",
                "evaluation case execution failed",
            )
        duration_ms = max(0, int((time.perf_counter() - started) * 1000))
        return EvalCaseExecution(
            case_id=case.case_id,
            status="passed" if result.passed else "failed",
            subject=case.subject,
            adapter=case.adapter,
            source_run_id=None if binding is None else binding.source_run_id,
            passed=result.passed,
            metrics=result.metrics,
            output=result.output,
            violations=result.violations,
            duration_ms=duration_ms,
            error_code=None,
        )


def _error_execution(
    case: EvalCaseDefinition,
    binding: EvalCaseBinding | None,
    started: float,
    error_code: str,
    message: str,
) -> EvalCaseExecution:
    return EvalCaseExecution(
        case_id=case.case_id,
        status="error",
        subject=case.subject,
        adapter=case.adapter,
        source_run_id=None if binding is None else binding.source_run_id,
        passed=False,
        metrics=[],
        output={},
        violations=[message],
        duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
        error_code=error_code,
    )
