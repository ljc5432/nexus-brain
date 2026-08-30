from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from nexus_core.evaluation.adapters import EvaluationAdapterContext
from nexus_core.evaluation.compare import EvaluationComparator
from nexus_core.evaluation.datasets import EvalDatasetRegistry
from nexus_core.evaluation.repository import (
    EvalCaseResultRepository,
    EvalMetricResultRepository,
    EvalRunRepository,
    ReleaseGateRunRepository,
)
from nexus_core.evaluation.runner import EvaluationRunner
from nexus_core.evaluation.schemas import (
    AdapterExecutionResult,
    EvalCaseBinding,
    EvalCaseDefinition,
    MetricObservation,
)
from nexus_core.storage import StorageRuntime


class FakeAdapter:
    name = "fake"

    async def execute(
        self,
        case: EvalCaseDefinition,
        binding: EvalCaseBinding,
        context: EvaluationAdapterContext,
    ) -> AdapterExecutionResult:
        del context
        if binding.payload.get("explode") or case.input.get("explode"):
            raise RuntimeError("synthetic failure")
        raw_value = binding.payload.get("value", case.input["value"])
        value = float(raw_value)
        return AdapterExecutionResult(
            passed=value >= 0.5,
            metrics=[MetricObservation(key="golden_task_success", value=value)],
            output={"value": value},
            violations=[] if value >= 0.5 else ["below expected quality"],
        )


def _write_dataset(path: Path, *, values: list[dict[str, object]]) -> None:
    cases = [
        {
            "case_id": f"case-{index}",
            "subject": "action",
            "adapter": "fake",
            "input": value,
        }
        for index, value in enumerate(values, start=1)
    ]
    path.write_text(
        json.dumps(
            {
                "schema_version": "nexus-eval-dataset-v1",
                "dataset_id": "runner-eval",
                "version": "1.0.0",
                "name": "Runner evaluation",
                "cases": cases,
            }
        ),
        encoding="utf-8",
    )


def test_runner_persists_case_results_metrics_snapshot_and_gate(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "datasets"
    dataset_dir.mkdir()
    _write_dataset(dataset_dir / "runner.json", values=[{"value": 1.0}, {"value": 0.8}])
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        runner = EvaluationRunner(
            storage=storage,
            dataset_registry=EvalDatasetRegistry(dataset_dir),
            repository_root=tmp_path,
            adapters={"fake": FakeAdapter()},
            max_concurrency=2,
        )
        result = asyncio.run(runner.run("runner-eval", code_revision="abc123"))

        assert result.status == "completed"
        assert result.gate.status == "warn"
        assert result.metrics[0].key == "golden_task_success"
        assert result.metrics[0].value == 0.9
        assert len(result.subject_fingerprint) == 64

        with storage.session() as session:
            persisted = EvalRunRepository(session).get(result.run_id)
            assert persisted is not None
            assert persisted.status == "completed"
            assert json.loads(persisted.subject_snapshot_json)["code_revision"] == "abc123"
            assert len(EvalCaseResultRepository(session).list_for_run(result.run_id)) == 2
            aggregate = EvalMetricResultRepository(session).list_for_run(
                result.run_id, scope="aggregate"
            )
            assert [(item.metric_key, item.value) for item in aggregate] == [
                ("golden_task_success", 0.9)
            ]
            assert ReleaseGateRunRepository(session).get_for_eval_run(result.run_id) is not None
    finally:
        storage.close()


def test_runner_isolates_case_errors_and_comparator_reports_delta(tmp_path: Path) -> None:
    dataset_dir = tmp_path / "datasets"
    dataset_dir.mkdir()
    dataset_path = dataset_dir / "runner.json"
    _write_dataset(dataset_path, values=[{"value": 0.6}])
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        runner = EvaluationRunner(
            storage=storage,
            dataset_registry=EvalDatasetRegistry(dataset_dir),
            repository_root=tmp_path,
            adapters={"fake": FakeAdapter()},
        )
        baseline = asyncio.run(runner.run("runner-eval"))

        candidate = asyncio.run(
            runner.run(
                "runner-eval",
                baseline_run_id=baseline.run_id,
                bindings={
                    "case-1": EvalCaseBinding(payload={"value": 0.9}),
                },
            )
        )
        comparison = EvaluationComparator(storage=storage).compare(
            baseline.run_id,
            candidate.run_id,
        )
        assert comparison.metrics[0].metric_key == "golden_task_success"
        assert comparison.metrics[0].delta == pytest.approx(0.3)

        _write_dataset(dataset_path, values=[{"value": 1.0}, {"value": 1.0}])
        errored = asyncio.run(
            runner.run(
                "runner-eval",
                bindings={
                    "case-2": EvalCaseBinding(payload={"explode": True}),
                },
            )
        )
        assert errored.status == "completed_with_errors"
        assert [case.status for case in errored.cases] == ["passed", "error"]
        assert errored.cases[1].error_code == "EVAL_CASE_EXECUTION_FAILED"
    finally:
        storage.close()
