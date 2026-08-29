from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MemoryCandidateModel,
    MemoryModel,
    ThreadSummaryModel,
)


class ThreadSummaryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_for_conversation(self, conversation_id: str) -> ThreadSummaryModel | None:
        statement = select(ThreadSummaryModel).where(
            ThreadSummaryModel.conversation_id == conversation_id
        )
        return self.session.scalar(statement)

    def list_for_workspace(self, workspace_id: str, *, limit: int = 10) -> list[ThreadSummaryModel]:
        statement = (
            select(ThreadSummaryModel)
            .join(
                ConversationModel,
                ConversationModel.id == ThreadSummaryModel.conversation_id,
            )
            .where(
                ThreadSummaryModel.workspace_id == workspace_id,
                ConversationModel.archived_at.is_(None),
            )
            .order_by(ThreadSummaryModel.updated_at.desc())
            .limit(limit)
        )
        return list(self.session.scalars(statement))

    def add(self, summary: ThreadSummaryModel) -> None:
        self.session.add(summary)


class MemoryCandidateRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, candidate_id: str) -> MemoryCandidateModel | None:
        return self.session.get(MemoryCandidateModel, candidate_id)

    def list_pending_for_workspace(self, workspace_id: str) -> list[MemoryCandidateModel]:
        statement = (
            select(MemoryCandidateModel)
            .join(
                ConversationModel,
                ConversationModel.id == MemoryCandidateModel.conversation_id,
            )
            .where(
                MemoryCandidateModel.workspace_id == workspace_id,
                MemoryCandidateModel.status == "pending",
                ConversationModel.archived_at.is_(None),
            )
            .order_by(MemoryCandidateModel.created_at.desc())
        )
        return list(self.session.scalars(statement))

    def pending_duplicate(
        self,
        *,
        workspace_id: str,
        normalized_content: str,
        scope_type: str,
        scope_id: str | None,
    ) -> MemoryCandidateModel | None:
        statement = select(MemoryCandidateModel).where(
            MemoryCandidateModel.workspace_id == workspace_id,
            MemoryCandidateModel.status == "pending",
            MemoryCandidateModel.normalized_content == normalized_content,
            MemoryCandidateModel.scope_type == scope_type,
            MemoryCandidateModel.scope_id == scope_id,
        )
        return self.session.scalar(statement)

    def add(self, candidate: MemoryCandidateModel) -> None:
        self.session.add(candidate)


class MemoryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, memory_id: str) -> MemoryModel | None:
        return self.session.get(MemoryModel, memory_id)

    def list_visible_active(self, workspace_id: str) -> list[MemoryModel]:
        statement = (
            select(MemoryModel)
            .where(
                MemoryModel.deleted_at.is_(None),
                MemoryModel.superseded_by.is_(None),
                or_(
                    MemoryModel.scope_type == "user_global",
                    (
                        (MemoryModel.scope_type == "workspace")
                        & (MemoryModel.scope_id == workspace_id)
                    ),
                ),
            )
            .order_by(MemoryModel.updated_at.desc(), MemoryModel.created_at.desc())
        )
        return list(self.session.scalars(statement))

    def active_duplicate(
        self,
        *,
        workspace_id: str,
        normalized_content: str,
        scope_type: str,
        scope_id: str | None,
    ) -> MemoryModel | None:
        statement = select(MemoryModel).where(
            MemoryModel.deleted_at.is_(None),
            MemoryModel.superseded_by.is_(None),
            MemoryModel.normalized_content == normalized_content,
            MemoryModel.scope_type == scope_type,
            MemoryModel.scope_id == scope_id,
            or_(
                MemoryModel.scope_type == "user_global",
                ((MemoryModel.scope_type == "workspace") & (MemoryModel.scope_id == workspace_id)),
            ),
        )
        return self.session.scalar(statement)

    def add(self, memory: MemoryModel) -> None:
        self.session.add(memory)


class MemoryConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def completed_messages(
        self,
        conversation_id: str,
        *,
        after_created_at: datetime | None = None,
        limit: int | None = None,
    ) -> list[ConversationMessageModel]:
        statement = select(ConversationMessageModel).where(
            ConversationMessageModel.conversation_id == conversation_id,
            ConversationMessageModel.status == "completed",
        )
        if after_created_at is not None:
            statement = statement.where(ConversationMessageModel.created_at > after_created_at)
        statement = statement.order_by(
            ConversationMessageModel.created_at.asc(),
            ConversationMessageModel.id.asc(),
        )
        if limit is not None:
            statement = statement.limit(limit)
        return list(self.session.scalars(statement))

    def get_message(self, message_id: str) -> ConversationMessageModel | None:
        return self.session.get(ConversationMessageModel, message_id)
