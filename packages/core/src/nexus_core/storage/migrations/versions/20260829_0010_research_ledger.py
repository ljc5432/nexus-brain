"""research evidence ledger execution boundary

Revision ID: 20260829_0010
Revises: 20260829_0009
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0010"
down_revision: str | None = "20260829_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_runs") as batch:
        batch.add_column(
            sa.Column("ledger_completed_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.create_index(
        "ix_research_runs_ledger_queue",
        "research_runs",
        ["status", "ledger_completed_at", "evidence_completed_at", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_research_runs_ledger_queue", table_name="research_runs")
    with op.batch_alter_table("research_runs") as batch:
        batch.drop_column("ledger_completed_at")
