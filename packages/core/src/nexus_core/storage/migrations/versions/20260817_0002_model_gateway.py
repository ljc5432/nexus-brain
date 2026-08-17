"""model gateway

Revision ID: 20260817_0002
Revises: 20260815_0001
Create Date: 2026-08-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260817_0002"
down_revision: str | None = "20260815_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_providers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("name_key", sa.String(length=160), nullable=False),
        sa.Column("provider_type", sa.String(length=32), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("requires_credential", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider_type IN ('openai', 'openai_compatible')",
            name="ck_model_providers_provider_type",
        ),
        sa.CheckConstraint(
            "timeout_seconds BETWEEN 5 AND 300",
            name="ck_model_providers_timeout",
        ),
        sa.CheckConstraint(
            "max_retries BETWEEN 0 AND 5",
            name="ck_model_providers_max_retries",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name_key", name="uq_model_providers_name_key"),
    )

    op.create_table(
        "model_profiles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("provider_id", sa.String(length=36), nullable=False),
        sa.Column("model_key", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("can_generate", sa.Boolean(), nullable=False),
        sa.Column("can_stream", sa.Boolean(), nullable=False),
        sa.Column("can_embed", sa.Boolean(), nullable=False),
        sa.Column("can_tools", sa.Boolean(), nullable=False),
        sa.Column("can_structured_output", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["provider_id"], ["model_providers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_id", "model_key", name="uq_model_profiles_provider_key"),
    )
    op.create_index("ix_model_profiles_provider_id", "model_profiles", ["provider_id"])

    op.create_table(
        "model_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("default_generation_model_id", sa.String(length=36), nullable=True),
        sa.Column("default_embedding_model_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_model_settings_singleton"),
        sa.ForeignKeyConstraint(
            ["default_generation_model_id"],
            ["model_profiles.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["default_embedding_model_id"],
            ["model_profiles.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        sa.text(
            "INSERT INTO model_settings "
            "(id, default_generation_model_id, default_embedding_model_id, updated_at) "
            "VALUES (1, NULL, NULL, CURRENT_TIMESTAMP)"
        )
    )


def downgrade() -> None:
    op.drop_table("model_settings")
    op.drop_index("ix_model_profiles_provider_id", table_name="model_profiles")
    op.drop_table("model_profiles")
    op.drop_table("model_providers")
