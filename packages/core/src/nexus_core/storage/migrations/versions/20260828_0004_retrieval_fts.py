"""retrieval fts5 index

Revision ID: 20260828_0004
Revises: 20260817_0003
Create Date: 2026-08-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260828_0004"
down_revision: str | None = "20260817_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # FTS5 is a rebuildable lexical index over document_chunks. SQLite remains the business source
    # of truth; the virtual table and triggers only mirror searchable chunk text.
    op.execute(
        """
        CREATE VIRTUAL TABLE document_chunks_fts USING fts5(
            chunk_id UNINDEXED,
            document_id UNINDEXED,
            workspace_id UNINDEXED,
            text,
            tokenize='trigram'
        )
        """
    )
    op.execute(
        """
        INSERT INTO document_chunks_fts(rowid, chunk_id, document_id, workspace_id, text)
        SELECT rowid, id, document_id, workspace_id, text
        FROM document_chunks
        """
    )
    op.execute(
        """
        CREATE TRIGGER document_chunks_fts_ai
        AFTER INSERT ON document_chunks
        BEGIN
            INSERT INTO document_chunks_fts(rowid, chunk_id, document_id, workspace_id, text)
            VALUES (new.rowid, new.id, new.document_id, new.workspace_id, new.text);
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER document_chunks_fts_ad
        AFTER DELETE ON document_chunks
        BEGIN
            DELETE FROM document_chunks_fts WHERE rowid = old.rowid;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER document_chunks_fts_au
        AFTER UPDATE OF id, document_id, workspace_id, text ON document_chunks
        BEGIN
            DELETE FROM document_chunks_fts WHERE rowid = old.rowid;
            INSERT INTO document_chunks_fts(rowid, chunk_id, document_id, workspace_id, text)
            VALUES (new.rowid, new.id, new.document_id, new.workspace_id, new.text);
        END
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS document_chunks_fts_au")
    op.execute("DROP TRIGGER IF EXISTS document_chunks_fts_ad")
    op.execute("DROP TRIGGER IF EXISTS document_chunks_fts_ai")
    op.execute("DROP TABLE IF EXISTS document_chunks_fts")
