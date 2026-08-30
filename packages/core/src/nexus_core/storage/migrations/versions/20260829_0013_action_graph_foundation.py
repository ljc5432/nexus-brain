"""action graph security and durable foundation

Revision ID: 20260829_0013
Revises: 20260829_0012
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0013"
down_revision: str | None = "20260829_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "action_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("current_step", sa.String(length=160), nullable=True),
        sa.Column("generation_model_id", sa.String(length=36), nullable=True),
        sa.Column("plan_json", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lock_owner", sa.String(length=80), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'waiting_approval', 'completed', "
            "'failed', 'cancelled')",
            name="ck_action_runs_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["generation_model_id"],
            ["model_profiles.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_action_runs_workspace_status_updated",
        "action_runs",
        ["workspace_id", "status", "updated_at"],
    )

    op.create_table(
        "action_steps",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("step_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'waiting_approval', 'completed', "
            "'failed', 'cancelled')",
            name="ck_action_steps_status",
        ),
        sa.CheckConstraint("attempt_no >= 1", name="ck_action_steps_attempt_no"),
        sa.ForeignKeyConstraint(["run_id"], ["action_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "step_key",
            "attempt_no",
            name="uq_action_steps_run_key_attempt",
        ),
    )
    op.create_index(
        "ix_action_steps_run_started",
        "action_steps",
        ["run_id", "started_at"],
    )

    op.create_table(
        "tool_calls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("step_id", sa.String(length=36), nullable=True),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("tool_name", sa.String(length=120), nullable=False),
        sa.Column("risk", sa.String(length=16), nullable=False),
        sa.Column("args_json", sa.Text(), nullable=False),
        sa.Column("args_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("policy_decision", sa.String(length=24), nullable=True),
        sa.Column("policy_reason", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("result_ref", sa.String(length=700), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "risk IN ('read', 'write', 'destructive', 'external')",
            name="ck_tool_calls_risk",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'waiting_approval', 'running', 'completed', 'failed', "
            "'cancelled', 'rejected', 'denied')",
            name="ck_tool_calls_status",
        ),
        sa.CheckConstraint(
            "policy_decision IS NULL OR policy_decision IN ('allow', 'approval_required', 'deny')",
            name="ck_tool_calls_policy_decision",
        ),
        sa.CheckConstraint("attempt_no >= 1", name="ck_tool_calls_attempt_no"),
        sa.ForeignKeyConstraint(["run_id"], ["action_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_id"], ["action_steps.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_tool_calls_idempotency_key"),
    )
    op.create_index(
        "ix_tool_calls_run_status_created",
        "tool_calls",
        ["run_id", "status", "created_at"],
    )
    op.create_index(
        "ix_tool_calls_workspace_tool_created",
        "tool_calls",
        ["workspace_id", "tool_name", "created_at"],
    )

    op.create_table(
        "action_approvals",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("tool_call_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("risk", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("affected_resource", sa.String(length=700), nullable=True),
        sa.Column("requested_args_json", sa.Text(), nullable=False),
        sa.Column("resolved_args_json", sa.Text(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'resolved')",
            name="ck_action_approvals_status",
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('approve', 'reject', 'edit')",
            name="ck_action_approvals_decision",
        ),
        sa.CheckConstraint(
            "risk IN ('write', 'destructive', 'external')",
            name="ck_action_approvals_risk",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["action_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tool_call_id"], ["tool_calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tool_call_id", name="uq_action_approvals_tool_call"),
    )
    op.create_index(
        "ix_action_approvals_workspace_status_requested",
        "action_approvals",
        ["workspace_id", "status", "requested_at"],
    )

    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("relative_path", sa.String(length=700), nullable=False),
        sa.Column("media_type", sa.String(length=120), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column("created_by_action_run_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("current_version >= 1", name="ck_artifacts_current_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["created_by_action_run_id"], ["action_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "relative_path",
            name="uq_artifacts_workspace_path",
        ),
    )
    op.create_index(
        "ix_artifacts_workspace_updated",
        "artifacts",
        ["workspace_id", "updated_at"],
    )

    op.create_table(
        "artifact_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("artifact_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("created_by_tool_call_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_artifact_versions_version"),
        sa.CheckConstraint("byte_size >= 0", name="ck_artifact_versions_byte_size"),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["created_by_tool_call_id"], ["tool_calls.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "artifact_id",
            "version",
            name="uq_artifact_versions_artifact_version",
        ),
    )
    op.create_index(
        "ix_artifact_versions_artifact_created",
        "artifact_versions",
        ["artifact_id", "created_at"],
    )

    op.create_table(
        "tasks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_action_run_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('todo', 'in_progress', 'done', 'cancelled')",
            name="ck_tasks_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["created_by_action_run_id"], ["action_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tasks_workspace_status_updated",
        "tasks",
        ["workspace_id", "status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_workspace_status_updated", table_name="tasks")
    op.drop_table("tasks")
    op.drop_index("ix_artifact_versions_artifact_created", table_name="artifact_versions")
    op.drop_table("artifact_versions")
    op.drop_index("ix_artifacts_workspace_updated", table_name="artifacts")
    op.drop_table("artifacts")
    op.drop_index("ix_action_approvals_workspace_status_requested", table_name="action_approvals")
    op.drop_table("action_approvals")
    op.drop_index("ix_tool_calls_workspace_tool_created", table_name="tool_calls")
    op.drop_index("ix_tool_calls_run_status_created", table_name="tool_calls")
    op.drop_table("tool_calls")
    op.drop_index("ix_action_steps_run_started", table_name="action_steps")
    op.drop_table("action_steps")
    op.drop_index("ix_action_runs_workspace_status_updated", table_name="action_runs")
    op.drop_table("action_runs")
