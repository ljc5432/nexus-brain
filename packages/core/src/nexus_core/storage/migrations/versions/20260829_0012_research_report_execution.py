"""research synthesis, citation validation, and final report execution

Revision ID: 20260829_0012
Revises: 20260829_0011
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0012"
down_revision: str | None = "20260829_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_runs") as batch:
        batch.add_column(
            sa.Column(
                "report_requested",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(
            sa.Column("synthesis_completed_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(
            sa.Column("report_completed_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.create_index(
        "ix_research_runs_report_queue",
        "research_runs",
        ["status", "report_requested", "report_completed_at", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_research_runs_report_queue", table_name="research_runs")
    with op.batch_alter_table("research_runs") as batch:
        batch.drop_column("report_completed_at")
        batch.drop_column("synthesis_completed_at")
        batch.drop_column("report_requested")
