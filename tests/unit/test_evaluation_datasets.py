import json
from pathlib import Path

import pytest
from nexus_core.evaluation.datasets import EvalDatasetRegistry, dataset_fingerprint
from nexus_core.evaluation.schemas import EvalDatasetDefinition


def _dataset_payload() -> dict[str, object]:
    return {
        "schema_version": "nexus-eval-dataset-v1",
        "dataset_id": "unit-eval",
        "version": "1.0.0",
        "name": "Unit evaluation",
        "cases": [
            {
                "case_id": "case-a",
                "subject": "research",
                "adapter": "fake",
                "input": {"value": 1},
            }
        ],
    }


def test_dataset_registry_loads_versioned_contract_and_has_stable_fingerprint(
    tmp_path: Path,
) -> None:
    payload = _dataset_payload()
    path = tmp_path / "unit_eval_v1.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    registry = EvalDatasetRegistry(tmp_path)
    dataset = registry.get("unit-eval", version="1.0.0")

    assert dataset.dataset_id == "unit-eval"
    assert dataset.version == "1.0.0"
    assert dataset_fingerprint(dataset) == dataset_fingerprint(
        EvalDatasetDefinition.model_validate(payload)
    )
    assert len(dataset_fingerprint(dataset)) == 64


def test_dataset_rejects_duplicate_case_ids() -> None:
    payload = _dataset_payload()
    cases = list(payload["cases"])  # type: ignore[arg-type]
    cases.append(dict(cases[0]))
    payload["cases"] = cases

    with pytest.raises(ValueError, match="case_id values must be unique"):
        EvalDatasetDefinition.model_validate(payload)
