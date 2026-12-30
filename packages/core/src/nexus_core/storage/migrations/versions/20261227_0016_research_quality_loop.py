"""Bounded research quality loop and durable physical-call accounting."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261227_0016"
down_revision: str | None = "20260830_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RUN_INTS = {
    "contract_version": "1",
    "evidence_revision": "0",
    "repair_round": "0",
    "supplemental_query_count": "0",
    "retrieval_query_count": "0",
}
_RUN_TEXT = ["assessment_json", "budget_state_json", "allowed_document_ids_json"]


def upgrade() -> None:
    for name, default in _RUN_INTS.items():
        op.add_column(
            "research_runs", sa.Column(name, sa.Integer(), nullable=False, server_default=default)
        )
    for name in ["ledger_revision", "assessment_revision"]:
        op.add_column("research_runs", sa.Column(name, sa.Integer(), nullable=True))
    for name in _RUN_TEXT:
        op.add_column("research_runs", sa.Column(name, sa.Text(), nullable=True))
    op.add_column(
        "research_runs",
        sa.Column("quality_status", sa.String(32), nullable=False, server_default="not_assessed"),
    )
    op.add_column("research_runs", sa.Column("stop_reason", sa.String(160), nullable=True))
    for name in ["criterion_ids_json", "query_history_json"]:
        op.add_column(
            "research_sub_questions",
            sa.Column(name, sa.Text(), nullable=False, server_default="[]"),
        )
    op.add_column(
        "research_sub_questions",
        sa.Column("outcome_status", sa.String(24), nullable=False, server_default="pending"),
    )
    op.add_column("research_sub_questions", sa.Column("task_result_json", sa.Text(), nullable=True))
    op.add_column(
        "research_reports",
        sa.Column("evidence_revision", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("research_reports", sa.Column("semantic_review_json", sa.Text(), nullable=True))
    op.create_table(
        "research_artifact_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("evidence_revision", sa.Integer(), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "research_model_call_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("operation", sa.String(160), nullable=False),
        sa.Column("model_id", sa.String(160), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reserved_cost_micros", sa.Integer(), nullable=False),
        sa.Column("actual_cost_micros", sa.Integer(), nullable=True),
        sa.Column("request_id", sa.String(240), nullable=True),
        sa.Column("usage_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("research_model_call_attempts")
    op.drop_table("research_artifact_versions")
    with op.batch_alter_table("research_reports") as batch:
        batch.drop_column("semantic_review_json")
        batch.drop_column("evidence_revision")
    with op.batch_alter_table("research_sub_questions") as batch:
        for name in [
            "criterion_ids_json",
            "query_history_json",
            "outcome_status",
            "task_result_json",
        ]:
            batch.drop_column(name)
    with op.batch_alter_table("research_runs") as batch:
        for name in [
            *_RUN_INTS,
            *_RUN_TEXT,
            "ledger_revision",
            "assessment_revision",
            "quality_status",
            "stop_reason",
        ]:
            batch.drop_column(name)
