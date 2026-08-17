from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    """Return one canonical UTC timestamp for persisted business records."""

    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base.

    ORM tables stay in the storage package while HTTP schemas/business rules live in domain
    packages. This prevents API contracts from accidentally becoming persistence contracts.
    """


class WorkspaceModel(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    name_key: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppStateModel(Base):
    """Singleton row for desktop-wide persistent Workspace state."""

    __tablename__ = "app_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_app_state_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    active_workspace_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModelProviderModel(Base):
    """Non-secret provider configuration.

    Credentials are intentionally absent. Provider UUIDs are used only as keys into the OS
    credential store, so copying the SQLite database does not copy model API secrets.
    """

    __tablename__ = "model_providers"
    __table_args__ = (
        CheckConstraint(
            "provider_type IN ('openai', 'openai_compatible')",
            name="ck_model_providers_provider_type",
        ),
        CheckConstraint(
            "timeout_seconds BETWEEN 5 AND 300",
            name="ck_model_providers_timeout",
        ),
        CheckConstraint(
            "max_retries BETWEEN 0 AND 5",
            name="ck_model_providers_max_retries",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    name_key: Mapped[str] = mapped_column(String(160), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    requires_credential: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModelProfileModel(Base):
    """Registered model plus capability metadata used for capability-driven routing."""

    __tablename__ = "model_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    provider_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("model_providers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    model_key: Mapped[str] = mapped_column(String(200), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    can_generate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_stream: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_embed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_tools: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_structured_output: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModelSettingsModel(Base):
    """Singleton app-level default model bindings.

    S3 keeps defaults global. Workspace-specific overrides can be added later without changing the
    provider/credential boundary.
    """

    __tablename__ = "model_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_model_settings_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_generation_model_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("model_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    default_embedding_model_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("model_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
