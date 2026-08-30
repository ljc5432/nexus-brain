"""feedback to evaluation candidate loop

Revision ID: 20260830_0015
Revises: 20260830_0014
Create Date: 2026-08-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260830_0015"
down_revision: str | None = "20260830_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feedback_candidates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("source_type", sa.String(length=24), nullable=False),
        sa.Column("source_run_id", sa.String(length=36), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("proposed_case_json", sa.Text(), nullable=True),
        sa.Column("confirmed_case_json", sa.Text(), nullable=True),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source_type IN ('assistant', 'research', 'action', 'evaluation')",
            name="ck_feedback_candidates_source_type",
        ),
        sa.CheckConstraint(
            "rating IN ('up', 'down')",
            name="ck_feedback_candidates_rating",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name="ck_feedback_candidates_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_feedback_candidates_workspace_status",
        "feedback_candidates",
        ["workspace_id", "status", "created_at"],
    )
    op.create_index(
        "ix_feedback_candidates_source",
        "feedback_candidates",
        ["source_type", "source_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_feedback_candidates_source", table_name="feedback_candidates")
    op.drop_index("ix_feedback_candidates_workspace_status", table_name="feedback_candidates")
    op.drop_table("feedback_candidates")
