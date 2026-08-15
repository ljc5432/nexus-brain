from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    """Return one canonical UTC timestamp for persisted business records."""

    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base.

    S2 deliberately keeps ORM models inside the storage package. API/Pydantic schemas live in the
    workspace domain so HTTP contracts do not become database models by accident.
    """


class WorkspaceModel(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    # name_key is a Python-normalized value used by a partial unique index for active workspaces.
    # It lets an archived workspace release its old name without hard-deleting history.
    name_key: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppStateModel(Base):
    """Singleton row for desktop-wide persistent state.

    Only active workspace selection belongs here in S2. Model/provider preferences are intentionally
    deferred to S3 instead of pre-creating unused settings.
    """

    __tablename__ = "app_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_app_state_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    active_workspace_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
