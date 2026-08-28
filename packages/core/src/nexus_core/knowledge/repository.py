from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentFileModel,
    DocumentModel,
    IngestionJobAttemptModel,
    IngestionJobModel,
)


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_workspace(
        self, workspace_id: str, *, include_archived: bool = False
    ) -> list[DocumentModel]:
        statement = select(DocumentModel).where(DocumentModel.workspace_id == workspace_id)
        if not include_archived:
            statement = statement.where(DocumentModel.archived_at.is_(None))
        statement = statement.order_by(DocumentModel.created_at.desc())
        return list(self.session.scalars(statement))

    def get(self, document_id: str) -> DocumentModel | None:
        return self.session.get(DocumentModel, document_id)

    def find_active_by_hash(self, workspace_id: str, content_hash: str) -> DocumentModel | None:
        statement = select(DocumentModel).where(
            DocumentModel.workspace_id == workspace_id,
            DocumentModel.content_hash == content_hash,
            DocumentModel.archived_at.is_(None),
        )
        return self.session.scalar(statement)

    def add(self, document: DocumentModel) -> None:
        self.session.add(document)

    def retrieval_targets(self, workspace_id: str) -> list[tuple[str, str]]:
        statement = (
            select(DocumentModel.embedding_model_id, DocumentModel.qdrant_collection)
            .where(
                DocumentModel.workspace_id == workspace_id,
                DocumentModel.status == "ready",
                DocumentModel.archived_at.is_(None),
                DocumentModel.embedding_model_id.is_not(None),
                DocumentModel.qdrant_collection.is_not(None),
            )
            .order_by(DocumentModel.updated_at.desc())
        )
        rows = self.session.execute(statement).all()
        targets: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for model_id, collection in rows:
            if model_id is None or collection is None:
                continue
            target = (str(model_id), str(collection))
            if target in seen:
                continue
            seen.add(target)
            targets.append(target)
        return targets


class DocumentFileRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_for_document(self, document_id: str) -> DocumentFileModel | None:
        statement = select(DocumentFileModel).where(DocumentFileModel.document_id == document_id)
        return self.session.scalar(statement)

    def add(self, file_record: DocumentFileModel) -> None:
        self.session.add(file_record)

    def delete(self, file_record: DocumentFileModel) -> None:
        self.session.delete(file_record)


class DocumentChunkRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, chunk_id: str) -> DocumentChunkModel | None:
        return self.session.get(DocumentChunkModel, chunk_id)

    def get_many(self, chunk_ids: list[str]) -> list[DocumentChunkModel]:
        if not chunk_ids:
            return []
        statement = select(DocumentChunkModel).where(DocumentChunkModel.id.in_(chunk_ids))
        return list(self.session.scalars(statement))

    def list_for_document(self, document_id: str) -> list[DocumentChunkModel]:
        statement = (
            select(DocumentChunkModel)
            .where(DocumentChunkModel.document_id == document_id)
            .order_by(DocumentChunkModel.chunk_index.asc())
        )
        return list(self.session.scalars(statement))

    def replace_for_document(self, document_id: str, chunks: list[DocumentChunkModel]) -> None:
        existing = self.list_for_document(document_id)
        for item in existing:
            self.session.delete(item)
        self.session.flush()
        self.session.add_all(chunks)

    def delete_for_document(self, document_id: str) -> None:
        for item in self.list_for_document(document_id):
            self.session.delete(item)

    def neighbors(
        self,
        document_id: str,
        *,
        chunk_index: int,
        window: int,
    ) -> list[DocumentChunkModel]:
        lower = max(0, chunk_index - window)
        upper = chunk_index + window
        statement = (
            select(DocumentChunkModel)
            .where(
                DocumentChunkModel.document_id == document_id,
                DocumentChunkModel.chunk_index.between(lower, upper),
            )
            .order_by(DocumentChunkModel.chunk_index.asc())
        )
        return list(self.session.scalars(statement))


class IngestionJobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_workspace(
        self,
        workspace_id: str,
        *,
        document_id: str | None = None,
    ) -> list[IngestionJobModel]:
        statement = select(IngestionJobModel).where(IngestionJobModel.workspace_id == workspace_id)
        if document_id is not None:
            statement = statement.where(IngestionJobModel.document_id == document_id)
        statement = statement.order_by(IngestionJobModel.created_at.desc())
        return list(self.session.scalars(statement))

    def get(self, job_id: str) -> IngestionJobModel | None:
        return self.session.get(IngestionJobModel, job_id)

    def active_for_document(self, document_id: str) -> list[IngestionJobModel]:
        statement = select(IngestionJobModel).where(
            IngestionJobModel.document_id == document_id,
            IngestionJobModel.status.in_(("pending", "running")),
        )
        return list(self.session.scalars(statement))

    def add(self, job: IngestionJobModel) -> None:
        self.session.add(job)

    def claim_next(self, *, worker_id: str, now: datetime) -> IngestionJobModel | None:
        candidate_id = self.session.scalar(
            select(IngestionJobModel.id)
            .where(
                IngestionJobModel.status == "pending",
                IngestionJobModel.available_at <= now,
            )
            .order_by(IngestionJobModel.created_at.asc())
            .limit(1)
        )
        if candidate_id is None:
            return None

        result = cast(
            CursorResult[Any],
            self.session.execute(
                update(IngestionJobModel)
                .where(
                    IngestionJobModel.id == candidate_id,
                    IngestionJobModel.status == "pending",
                )
                .values(
                    status="running",
                    stage="starting",
                    progress=1,
                    attempts=IngestionJobModel.attempts + 1,
                    started_at=func.coalesce(IngestionJobModel.started_at, now),
                    updated_at=now,
                    locked_at=now,
                    lock_owner=worker_id,
                    completed_at=None,
                )
            ),
        )
        if result.rowcount != 1:
            self.session.rollback()
            return None
        self.session.commit()
        return self.session.get(IngestionJobModel, candidate_id)

    def running(self) -> list[IngestionJobModel]:
        statement = select(IngestionJobModel).where(IngestionJobModel.status == "running")
        return list(self.session.scalars(statement))


class JobAttemptRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, attempt: IngestionJobAttemptModel) -> None:
        self.session.add(attempt)

    def active_for_job(self, job_id: str) -> IngestionJobAttemptModel | None:
        statement = (
            select(IngestionJobAttemptModel)
            .where(
                IngestionJobAttemptModel.job_id == job_id,
                IngestionJobAttemptModel.finished_at.is_(None),
            )
            .order_by(IngestionJobAttemptModel.attempt_no.desc())
            .limit(1)
        )
        return self.session.scalar(statement)

    def next_attempt_no(self, job_id: str) -> int:
        """Return a monotonic audit sequence independent from the current retry cycle."""

        current = self.session.scalar(
            select(func.max(IngestionJobAttemptModel.attempt_no)).where(
                IngestionJobAttemptModel.job_id == job_id
            )
        )
        return int(current or 0) + 1
