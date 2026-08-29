"""research graph durable contracts and evidence ledger

Revision ID: 20260829_0007
Revises: 20260828_0006
Create Date: 2026-08-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260829_0007"
down_revision: str | None = "20260828_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("current_step", sa.String(length=160), nullable=True),
        sa.Column("pause_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("generation_model_id", sa.String(length=36), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'paused', 'completed', 'failed', 'cancelled')",
            name="ck_research_runs_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["generation_model_id"],
            ["model_profiles.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_runs_workspace_status_updated",
        "research_runs",
        ["workspace_id", "status", "updated_at"],
    )
    op.create_index(
        "ix_research_runs_conversation_created",
        "research_runs",
        ["conversation_id", "created_at"],
    )

    op.create_table(
        "research_steps",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("step_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_research_steps_status",
        ),
        sa.CheckConstraint("attempt_no >= 1", name="ck_research_steps_attempt_no"),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "step_key",
            "attempt_no",
            name="uq_research_steps_run_key_attempt",
        ),
    )
    op.create_index(
        "ix_research_steps_run_started",
        "research_steps",
        ["run_id", "started_at"],
    )

    op.create_table(
        "research_sub_questions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("retrieval_trace_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "ordinal >= 1 AND ordinal <= 8",
            name="ck_research_sub_questions_ordinal",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_research_sub_questions_status",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "ordinal",
            name="uq_research_sub_questions_run_ordinal",
        ),
    )
    op.create_index(
        "ix_research_sub_questions_run_status",
        "research_sub_questions",
        ["run_id", "status", "ordinal"],
    )

    op.create_table(
        "research_evidence_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("document_title_snapshot", sa.String(length=240), nullable=False),
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("element_id", sa.String(length=160), nullable=True),
        sa.Column("parent_key", sa.String(length=240), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("normalized_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("source_metadata_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("chunk_index >= 0", name="ck_research_evidence_chunk_index"),
        sa.CheckConstraint("page IS NULL OR page >= 1", name="ck_research_evidence_page"),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chunk_id"], ["document_chunks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "chunk_id", name="uq_research_evidence_run_chunk"),
    )
    op.create_index(
        "ix_research_evidence_run_fingerprint",
        "research_evidence_items",
        ["run_id", "normalized_fingerprint"],
    )
    op.create_index(
        "ix_research_evidence_workspace_document",
        "research_evidence_items",
        ["workspace_id", "document_id"],
    )

    op.create_table(
        "research_evidence_links",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("sub_question_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False),
        sa.Column("final_rank", sa.Integer(), nullable=True),
        sa.Column("dense_score", sa.Float(), nullable=True),
        sa.Column("lexical_score", sa.Float(), nullable=True),
        sa.Column("fusion_score", sa.Float(), nullable=True),
        sa.Column("rerank_score", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "final_rank IS NULL OR final_rank >= 1",
            name="ck_research_evidence_rank",
        ),
        sa.ForeignKeyConstraint(
            ["sub_question_id"],
            ["research_sub_questions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["research_evidence_items.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "sub_question_id",
            "evidence_id",
            name="uq_research_evidence_links_question_evidence",
        ),
    )
    op.create_index(
        "ix_research_evidence_links_question_rank",
        "research_evidence_links",
        ["sub_question_id", "final_rank"],
    )

    op.create_table(
        "research_claims",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordinal >= 1", name="ck_research_claims_ordinal"),
        sa.CheckConstraint(
            "classification IN ('evidence_backed', 'inference', 'insufficient_evidence')",
            name="ck_research_claims_classification",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "ordinal", name="uq_research_claims_run_ordinal"),
    )
    op.create_index(
        "ix_research_claims_run_classification",
        "research_claims",
        ["run_id", "classification", "ordinal"],
    )

    op.create_table(
        "research_claim_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("claim_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False),
        sa.Column("relation", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "relation IN ('support', 'conflict')",
            name="ck_research_claim_evidence_relation",
        ),
        sa.ForeignKeyConstraint(["claim_id"], ["research_claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["research_evidence_items.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "claim_id",
            "evidence_id",
            "relation",
            name="uq_research_claim_evidence_relation",
        ),
    )
    op.create_index(
        "ix_research_claim_evidence_claim",
        "research_claim_evidence",
        ["claim_id", "relation"],
    )

    op.create_table(
        "research_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("executive_summary", sa.Text(), nullable=False),
        sa.Column("findings_json", sa.Text(), nullable=False),
        sa.Column("conflicts_uncertainty", sa.Text(), nullable=False),
        sa.Column("conclusion", sa.Text(), nullable=False),
        sa.Column("report_markdown", sa.Text(), nullable=False),
        sa.Column("citation_validation_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_research_reports_run"),
    )


def downgrade() -> None:
    op.drop_table("research_reports")
    op.drop_index("ix_research_claim_evidence_claim", table_name="research_claim_evidence")
    op.drop_table("research_claim_evidence")
    op.drop_index("ix_research_claims_run_classification", table_name="research_claims")
    op.drop_table("research_claims")
    op.drop_index(
        "ix_research_evidence_links_question_rank",
        table_name="research_evidence_links",
    )
    op.drop_table("research_evidence_links")
    op.drop_index(
        "ix_research_evidence_workspace_document",
        table_name="research_evidence_items",
    )
    op.drop_index(
        "ix_research_evidence_run_fingerprint",
        table_name="research_evidence_items",
    )
    op.drop_table("research_evidence_items")
    op.drop_index(
        "ix_research_sub_questions_run_status",
        table_name="research_sub_questions",
    )
    op.drop_table("research_sub_questions")
    op.drop_index("ix_research_steps_run_started", table_name="research_steps")
    op.drop_table("research_steps")
    op.drop_index("ix_research_runs_conversation_created", table_name="research_runs")
    op.drop_index("ix_research_runs_workspace_status_updated", table_name="research_runs")
    op.drop_table("research_runs")
