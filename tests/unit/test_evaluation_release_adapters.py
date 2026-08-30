from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from nexus_core.errors import ApiError
from nexus_core.evaluation.adapters import EvaluationAdapterContext
from nexus_core.evaluation.release import RetrievalBenchmarkFileAdapter
from nexus_core.evaluation.schemas import EvalCaseBinding, EvalCaseDefinition
from nexus_core.storage import StorageRuntime


def _case() -> EvalCaseDefinition:
    return EvalCaseDefinition(
        case_id="retrieval_benchmark",
        subject="retrieval",
        adapter="retrieval_benchmark_file",
    )


def test_retrieval_benchmark_adapter_uses_real_artifact_summary(tmp_path: Path) -> None:
    artifact = tmp_path / "evals" / "result.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(
        json.dumps(
            {
                "cases": [{"id": "one"}],
                "summary": {
                    "evaluation_contract_version": "retrieval-eval-v2",
                    "requested_top_k": 5,
                    "evaluated_top_k": 10,
                    "case_count": 1,
                    "recall_at_1": 0.8,
                    "recall_at_3": 0.9,
                    "recall_at_5": 0.9,
                    "mrr": 0.72,
                    "mrr_at_10": 0.72,
                    "ndcg_at_5": 0.81,
                    "context_precision": 0.2,
                },
            }
        ),
        encoding="utf-8",
    )
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        result = asyncio.run(
            RetrievalBenchmarkFileAdapter().execute(
                _case(),
                EvalCaseBinding(payload={"benchmark_path": "evals/result.json"}),
                EvaluationAdapterContext(storage=storage, repository_root=tmp_path),
            )
        )
    finally:
        storage.close()

    metrics = {item.key: item.value for item in result.metrics}
    assert result.passed is True
    assert metrics["recall_at_5"] == pytest.approx(0.9)
    assert metrics["mrr_at_10"] == pytest.approx(0.72)
    assert len(result.output["benchmark_sha256"]) == 64


def test_retrieval_benchmark_adapter_blocks_repository_escape(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        with pytest.raises(ApiError) as captured:
            asyncio.run(
                RetrievalBenchmarkFileAdapter().execute(
                    _case(),
                    EvalCaseBinding(payload={"benchmark_path": "../outside.json"}),
                    EvaluationAdapterContext(storage=storage, repository_root=tmp_path),
                )
            )
    finally:
        storage.close()

    assert captured.value.code == "EVAL_PATH_OUTSIDE_REPOSITORY"


def test_retrieval_benchmark_adapter_rejects_top5_mrr_as_g10_mrr_at_10(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "evals" / "legacy.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(
        json.dumps(
            {
                "summary": {
                    "case_count": 1,
                    "recall_at_5": 0.95,
                    "mrr": 0.99,
                    "evaluated_top_k": 5,
                }
            }
        ),
        encoding="utf-8",
    )
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        with pytest.raises(ApiError) as captured:
            asyncio.run(
                RetrievalBenchmarkFileAdapter().execute(
                    _case(),
                    EvalCaseBinding(payload={"benchmark_path": "evals/legacy.json"}),
                    EvaluationAdapterContext(storage=storage, repository_root=tmp_path),
                )
            )
    finally:
        storage.close()

    assert captured.value.code == "EVAL_RETRIEVAL_BENCHMARK_HORIZON_INVALID"


def test_retrieval_benchmark_adapter_fails_case_when_real_mrr_at_10_is_low(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "evals" / "low-mrr.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(
        json.dumps(
            {
                "summary": {
                    "evaluation_contract_version": "retrieval-eval-v2",
                    "requested_top_k": 5,
                    "evaluated_top_k": 10,
                    "case_count": 30,
                    "recall_at_5": 0.9,
                    "mrr": 0.66,
                    "mrr_at_10": 0.66,
                }
            }
        ),
        encoding="utf-8",
    )
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        result = asyncio.run(
            RetrievalBenchmarkFileAdapter().execute(
                _case(),
                EvalCaseBinding(payload={"benchmark_path": "evals/low-mrr.json"}),
                EvaluationAdapterContext(storage=storage, repository_root=tmp_path),
            )
        )
    finally:
        storage.close()

    assert result.passed is False
    assert "retrieval MRR@10 is below 0.70" in result.violations
