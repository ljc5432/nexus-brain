"""research retrieval and evidence execution boundary

Revision ID: 20260829_0009
Revises: 20260829_0008
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0009"
down_revision: str | None = "20260829_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_runs") as batch:
        batch.add_column(
            sa.Column("evidence_completed_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.create_index(
        "ix_research_runs_evidence_queue",
        "research_runs",
        ["status", "evidence_completed_at", "planning_completed_at", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_research_runs_evidence_queue", table_name="research_runs")
    with op.batch_alter_table("research_runs") as batch:
        batch.drop_column("evidence_completed_at")
