from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MessageCitationModel,
)


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_workspace(self, workspace_id: str) -> list[ConversationModel]:
        statement = (
            select(ConversationModel)
            .where(
                ConversationModel.workspace_id == workspace_id,
                ConversationModel.archived_at.is_(None),
            )
            .order_by(ConversationModel.updated_at.desc(), ConversationModel.created_at.desc())
        )
        return list(self.session.scalars(statement))

    def get(self, conversation_id: str) -> ConversationModel | None:
        return self.session.get(ConversationModel, conversation_id)

    def add(self, conversation: ConversationModel) -> None:
        self.session.add(conversation)


class ConversationMessageRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_conversation(self, conversation_id: str) -> list[ConversationMessageModel]:
        statement = (
            select(ConversationMessageModel)
            .where(ConversationMessageModel.conversation_id == conversation_id)
            .order_by(
                ConversationMessageModel.created_at.asc(),
                ConversationMessageModel.id.asc(),
            )
        )
        return list(self.session.scalars(statement))

    def recent_user_contents(self, conversation_id: str, *, limit: int = 4) -> list[str]:
        statement = (
            select(ConversationMessageModel.content)
            .where(
                ConversationMessageModel.conversation_id == conversation_id,
                ConversationMessageModel.role == "user",
                ConversationMessageModel.status == "completed",
            )
            .order_by(ConversationMessageModel.created_at.desc())
            .limit(limit)
        )
        return [str(value) for value in reversed(list(self.session.scalars(statement)))]

    def recent_completed(
        self,
        conversation_id: str,
        *,
        limit: int = 8,
    ) -> list[ConversationMessageModel]:
        statement = (
            select(ConversationMessageModel)
            .where(
                ConversationMessageModel.conversation_id == conversation_id,
                ConversationMessageModel.status == "completed",
            )
            .order_by(ConversationMessageModel.created_at.desc())
            .limit(limit)
        )
        return list(reversed(list(self.session.scalars(statement))))

    def get(self, message_id: str) -> ConversationMessageModel | None:
        return self.session.get(ConversationMessageModel, message_id)

    def add(self, message: ConversationMessageModel) -> None:
        self.session.add(message)


class MessageCitationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_message(self, message_id: str) -> list[MessageCitationModel]:
        statement = (
            select(MessageCitationModel)
            .where(MessageCitationModel.message_id == message_id)
            .order_by(MessageCitationModel.ordinal.asc())
        )
        return list(self.session.scalars(statement))

    def add_all(self, citations: list[MessageCitationModel]) -> None:
        self.session.add_all(citations)
