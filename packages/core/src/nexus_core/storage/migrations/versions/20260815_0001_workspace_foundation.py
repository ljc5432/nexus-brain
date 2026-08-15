"""workspace foundation

Revision ID: 20260815_0001
Revises: None
Create Date: 2026-08-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260815_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("name_key", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workspaces_archived_at", "workspaces", ["archived_at"], unique=False)
    op.create_index("ix_workspaces_updated_at", "workspaces", ["updated_at"], unique=False)
    # Only active workspaces need unique normalized names. Archiving releases the name while the
    # historical row remains available for later audit/recovery features.
    op.create_index(
        "uq_workspaces_active_name_key",
        "workspaces",
        ["name_key"],
        unique=True,
        sqlite_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "app_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("active_workspace_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_app_state_singleton"),
        sa.ForeignKeyConstraint(["active_workspace_id"], ["workspaces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        sa.text(
            "INSERT INTO app_state (id, active_workspace_id, updated_at) "
            "VALUES (1, NULL, CURRENT_TIMESTAMP)"
        )
    )


def downgrade() -> None:
    op.drop_table("app_state")
    op.drop_index("uq_workspaces_active_name_key", table_name="workspaces")
    op.drop_index("ix_workspaces_updated_at", table_name="workspaces")
    op.drop_index("ix_workspaces_archived_at", table_name="workspaces")
    op.drop_table("workspaces")
