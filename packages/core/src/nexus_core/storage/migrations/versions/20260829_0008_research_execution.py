"""research planning execution and durable worker claims

Revision ID: 20260829_0008
Revises: 20260829_0007
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0008"
down_revision: str | None = "20260829_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_runs") as batch:
        batch.add_column(sa.Column("scope_json", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("planning_completed_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(sa.Column("lock_owner", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))

    op.create_index(
        "ix_research_runs_planning_queue",
        "research_runs",
        ["status", "planning_completed_at", "created_at"],
    )
    op.create_index(
        "ix_research_runs_lock_owner",
        "research_runs",
        ["lock_owner", "locked_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_research_runs_lock_owner", table_name="research_runs")
    op.drop_index("ix_research_runs_planning_queue", table_name="research_runs")
    with op.batch_alter_table("research_runs") as batch:
        batch.drop_column("locked_at")
        batch.drop_column("lock_owner")
        batch.drop_column("planning_completed_at")
        batch.drop_column("scope_json")
