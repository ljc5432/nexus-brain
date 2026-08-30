from pathlib import Path

from nexus_core.release_identity import SCHEMA_HEAD
from nexus_core.storage import StorageRuntime
from sqlalchemy import text


def test_storage_bootstrap_enables_sqlite_safety_pragmas(tmp_path: Path) -> None:
    database_path = tmp_path / "database" / "nexus-brain.db"
    storage = StorageRuntime(database_path)
    try:
        storage.initialize()
        status = storage.status()

        assert database_path.is_file()
        assert status.ready is True
        assert status.database_path == str(database_path)
        assert status.journal_mode == "wal"
        assert status.foreign_keys is True
        assert status.migration_revision == SCHEMA_HEAD
        with storage.engine.connect() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'table'")
                )
            }
        with storage.engine.connect() as connection:
            sub_question_columns = {
                row[1]
                for row in connection.execute(text("PRAGMA table_info(research_sub_questions)"))
            }
            research_run_columns = {
                row[1] for row in connection.execute(text("PRAGMA table_info(research_runs)"))
            }
        assert "retrieval_query" in sub_question_columns
        assert {
            "report_requested",
            "synthesis_completed_at",
            "report_completed_at",
        } <= research_run_columns
        assert {
            "documents",
            "document_files",
            "document_chunks",
            "ingestion_jobs",
            "job_attempts",
            "document_chunks_fts",
            "conversations",
            "conversation_messages",
            "message_citations",
            "thread_summaries",
            "memory_candidates",
            "memories",
            "memories_fts",
            "research_runs",
            "research_steps",
            "research_sub_questions",
            "research_evidence_items",
            "research_evidence_links",
            "research_claims",
            "research_claim_evidence",
            "research_reports",
            "action_runs",
            "action_steps",
            "tool_calls",
            "action_approvals",
            "artifacts",
            "artifact_versions",
            "tasks",
            "eval_runs",
            "eval_case_results",
            "eval_metric_results",
            "release_gate_runs",
        } <= tables
    finally:
        storage.close()


def test_migration_is_idempotent(tmp_path: Path) -> None:
    database_path = tmp_path / "database" / "nexus-brain.db"

    first = StorageRuntime(database_path)
    try:
        first.initialize()
    finally:
        first.close()

    second = StorageRuntime(database_path)
    try:
        second.initialize()
        with second.engine.connect() as connection:
            workspace_table_count = connection.execute(
                text(
                    "SELECT COUNT(*) FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'workspaces'"
                )
            ).scalar_one()
        assert workspace_table_count == 1
    finally:
        second.close()
