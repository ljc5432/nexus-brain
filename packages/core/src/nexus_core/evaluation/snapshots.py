from __future__ import annotations

import hashlib

from nexus_core.evaluation.datasets import canonical_json, dataset_fingerprint
from nexus_core.evaluation.schemas import EvalDatasetDefinition, EvalSubjectSnapshot
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ModelSettingsModel


class EvalSubjectSnapshotBuilder:
    """Freeze the evaluation subject so baseline/candidate comparisons remain interpretable."""

    def __init__(self, *, storage: StorageRuntime) -> None:
        self.storage = storage

    def build(
        self,
        dataset: EvalDatasetDefinition,
        *,
        code_revision: str = "unknown",
        config: dict[str, object] | None = None,
    ) -> tuple[EvalSubjectSnapshot, str]:
        status = self.storage.status()
        with self.storage.session() as session:
            settings = session.get(ModelSettingsModel, 1)
            generation_model_id = None if settings is None else settings.default_generation_model_id
            embedding_model_id = None if settings is None else settings.default_embedding_model_id

        snapshot = EvalSubjectSnapshot(
            schema_revision=status.migration_revision,
            code_revision=code_revision,
            generation_model_id=generation_model_id,
            embedding_model_id=embedding_model_id,
            dataset_id=dataset.dataset_id,
            dataset_version=dataset.version,
            dataset_fingerprint=dataset_fingerprint(dataset),
            config=config or {},
        )
        fingerprint = hashlib.sha256(
            canonical_json(snapshot.model_dump(mode="json")).encode("utf-8")
        ).hexdigest()
        return snapshot, fingerprint
