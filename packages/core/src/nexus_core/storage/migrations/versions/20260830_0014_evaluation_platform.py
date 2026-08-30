"""evaluation platform durable contracts

Revision ID: 20260830_0014
Revises: 20260829_0013
Create Date: 2026-08-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260830_0014"
down_revision: str | None = "20260829_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "eval_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("dataset_id", sa.String(length=120), nullable=False),
        sa.Column("dataset_version", sa.String(length=80), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=True),
        sa.Column("baseline_run_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("subject_snapshot_json", sa.Text(), nullable=False),
        sa.Column("subject_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("aggregate_metrics_json", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'completed_with_errors', 'failed')",
            name="ck_eval_runs_status",
        ),
        sa.ForeignKeyConstraint(["baseline_run_id"], ["eval_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_eval_runs_dataset_created",
        "eval_runs",
        ["dataset_id", "dataset_version", "created_at"],
    )
    op.create_index(
        "ix_eval_runs_status_updated",
        "eval_runs",
        ["status", "updated_at"],
    )

    op.create_table(
        "eval_case_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("eval_run_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.String(length=120), nullable=False),
        sa.Column("subject", sa.String(length=24), nullable=False),
        sa.Column("adapter", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("source_run_id", sa.String(length=36), nullable=True),
        sa.Column("output_json", sa.Text(), nullable=False),
        sa.Column("violations_json", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('passed', 'failed', 'error', 'skipped')",
            name="ck_eval_case_results_status",
        ),
        sa.CheckConstraint("duration_ms >= 0", name="ck_eval_case_results_duration"),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("eval_run_id", "case_id", name="uq_eval_case_results_run_case"),
    )
    op.create_index(
        "ix_eval_case_results_run_status",
        "eval_case_results",
        ["eval_run_id", "status", "case_id"],
    )
    op.create_index(
        "ix_eval_case_results_source_run",
        "eval_case_results",
        ["source_run_id"],
    )

    op.create_table(
        "eval_metric_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("eval_run_id", sa.String(length=36), nullable=False),
        sa.Column("case_result_id", sa.String(length=36), nullable=True),
        sa.Column("scope", sa.String(length=160), nullable=False),
        sa.Column("metric_key", sa.String(length=120), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("aggregation", sa.String(length=16), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "aggregation IN ('mean', 'sum', 'min', 'max', 'last')",
            name="ck_eval_metric_results_aggregation",
        ),
        sa.CheckConstraint("sample_count >= 1", name="ck_eval_metric_results_sample_count"),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["case_result_id"],
            ["eval_case_results.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "eval_run_id",
            "scope",
            "metric_key",
            name="uq_eval_metric_results_run_scope_key",
        ),
    )
    op.create_index(
        "ix_eval_metric_results_run_scope",
        "eval_metric_results",
        ["eval_run_id", "scope", "metric_key"],
    )

    op.create_table(
        "release_gate_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("eval_run_id", sa.String(length=36), nullable=False),
        sa.Column("policy_id", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("strict", sa.Boolean(), nullable=False),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("violations_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pass', 'warn', 'fail')",
            name="ck_release_gate_runs_status",
        ),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("eval_run_id", name="uq_release_gate_runs_eval_run"),
    )
    op.create_index(
        "ix_release_gate_runs_status_created",
        "release_gate_runs",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_release_gate_runs_status_created", table_name="release_gate_runs")
    op.drop_table("release_gate_runs")
    op.drop_index("ix_eval_metric_results_run_scope", table_name="eval_metric_results")
    op.drop_table("eval_metric_results")
    op.drop_index("ix_eval_case_results_source_run", table_name="eval_case_results")
    op.drop_index("ix_eval_case_results_run_status", table_name="eval_case_results")
    op.drop_table("eval_case_results")
    op.drop_index("ix_eval_runs_status_updated", table_name="eval_runs")
    op.drop_index("ix_eval_runs_dataset_created", table_name="eval_runs")
    op.drop_table("eval_runs")
