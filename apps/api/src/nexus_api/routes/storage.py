from __future__ import annotations

from fastapi import APIRouter
from nexus_core.workspace.schemas import StorageStatusRead

from nexus_api.dependencies import StorageDependency

router = APIRouter(prefix="/api/v1/storage", tags=["storage"])


@router.get("/status", response_model=StorageStatusRead)
def storage_status(storage: StorageDependency) -> StorageStatusRead:
    status = storage.status()
    return StorageStatusRead(
        ready=status.ready,
        database_path=status.database_path,
        journal_mode=status.journal_mode,
        foreign_keys=status.foreign_keys,
        migration_revision=status.migration_revision,
    )
