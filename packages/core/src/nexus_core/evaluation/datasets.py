from __future__ import annotations

import hashlib
import json
from pathlib import Path

from nexus_core.errors import ApiError
from nexus_core.evaluation.schemas import EvalDatasetDefinition


def canonical_json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def dataset_fingerprint(dataset: EvalDatasetDefinition) -> str:
    encoded = canonical_json(dataset.model_dump(mode="json")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class EvalDatasetRegistry:
    """Load Git-versioned evaluation datasets without copying them into SQLite."""

    def __init__(self, dataset_dir: Path) -> None:
        self.dataset_dir = dataset_dir

    def list(self) -> list[EvalDatasetDefinition]:
        datasets: list[EvalDatasetDefinition] = []
        for path in sorted(self.dataset_dir.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                if payload.get("schema_version") != "nexus-eval-dataset-v1":
                    continue
                datasets.append(EvalDatasetDefinition.model_validate(payload))
            except (json.JSONDecodeError, ValueError) as error:
                raise ApiError(
                    code="EVAL_DATASET_INVALID",
                    message="An evaluation dataset is invalid.",
                    status_code=500,
                    details={"path": str(path), "reason": str(error)},
                ) from error
        return datasets

    def get(self, dataset_id: str, *, version: str | None = None) -> EvalDatasetDefinition:
        matches = [item for item in self.list() if item.dataset_id == dataset_id]
        if version is not None:
            matches = [item for item in matches if item.version == version]
        if not matches:
            raise ApiError(
                code="EVAL_DATASET_NOT_FOUND",
                message="The requested evaluation dataset does not exist.",
                status_code=404,
                details={"dataset_id": dataset_id, "version": version},
            )
        if version is None and len(matches) > 1:
            raise ApiError(
                code="EVAL_DATASET_VERSION_REQUIRED",
                message="Multiple versions exist; select one explicitly.",
                status_code=409,
                details={"dataset_id": dataset_id},
            )
        return matches[0]
