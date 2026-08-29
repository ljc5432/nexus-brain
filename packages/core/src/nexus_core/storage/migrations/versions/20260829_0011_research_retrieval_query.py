"""research retrieval-query separation

Revision ID: 20260829_0011
Revises: 20260829_0010
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0011"
down_revision: str | None = "20260829_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("research_sub_questions") as batch:
        batch.add_column(sa.Column("retrieval_query", sa.Text(), nullable=True))

    op.execute(
        "UPDATE research_sub_questions "
        "SET retrieval_query = question "
        "WHERE retrieval_query IS NULL OR trim(retrieval_query) = ''"
    )


def downgrade() -> None:
    with op.batch_alter_table("research_sub_questions") as batch:
        batch.drop_column("retrieval_query")
