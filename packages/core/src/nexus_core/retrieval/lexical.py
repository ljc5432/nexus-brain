from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

_CJK_SEQUENCE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_WORD = re.compile(r"[A-Za-z0-9_./:-]{3,}")
_MAX_TERMS = 32


@dataclass(frozen=True, slots=True)
class LexicalHit:
    chunk_id: str
    score: float


def build_fts_query(query: str) -> str | None:
    """Build a safe trigram-friendly FTS5 OR expression.

    ASCII identifiers/words are preserved as quoted terms. CJK sequences are expanded into
    three-character windows because SQLite's trigram tokenizer does not match shorter fragments.
    Queries that cannot produce a three-character term fall back to LIKE in ``search_lexical``.
    """

    terms: list[str] = []
    for match in _WORD.finditer(query):
        terms.append(match.group(0))

    for match in _CJK_SEQUENCE.finditer(query):
        value = match.group(0)
        if len(value) >= 3:
            terms.extend(value[index : index + 3] for index in range(len(value) - 2))

    unique: list[str] = []
    seen: set[str] = set()
    for term in terms:
        normalized = term.casefold()
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(term.replace('"', '""'))
        if len(unique) >= _MAX_TERMS:
            break

    if not unique:
        return None
    return " OR ".join(f'"{term}"' for term in unique)


def search_lexical(
    session: Session,
    *,
    workspace_id: str,
    query: str,
    limit: int,
) -> list[LexicalHit]:
    expression = build_fts_query(query)
    if expression is None:
        return _search_like(session, workspace_id=workspace_id, query=query, limit=limit)

    statement = text(
        """
        SELECT document_chunks_fts.chunk_id AS chunk_id,
               bm25(document_chunks_fts) AS bm25_score
        FROM document_chunks_fts
        JOIN document_chunks AS dc ON dc.id = document_chunks_fts.chunk_id
        JOIN documents AS d ON d.id = dc.document_id
        WHERE document_chunks_fts MATCH :query
          AND dc.workspace_id = :workspace_id
          AND d.status = 'ready'
          AND d.archived_at IS NULL
        ORDER BY bm25_score ASC, dc.chunk_index ASC
        LIMIT :limit
        """
    )
    try:
        rows = session.execute(
            statement,
            {"query": expression, "workspace_id": workspace_id, "limit": limit},
        ).all()
    except OperationalError:
        # A defensive fallback keeps short-lived developer databases queryable if an old SQLite
        # build lacks the trigram tokenizer. The G5A migration/test gate still verifies FTS5 on the
        # supported Windows runtime.
        return _search_like(session, workspace_id=workspace_id, query=query, limit=limit)

    return [
        LexicalHit(chunk_id=str(row.chunk_id), score=max(0.0, -float(row.bm25_score)))
        for row in rows
    ]


def _search_like(
    session: Session,
    *,
    workspace_id: str,
    query: str,
    limit: int,
) -> list[LexicalHit]:
    normalized = query.strip().casefold()
    if not normalized:
        return []
    escaped = normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = session.execute(
        text(
            """
            SELECT dc.id AS chunk_id,
                   dc.text AS text
            FROM document_chunks AS dc
            JOIN documents AS d ON d.id = dc.document_id
            WHERE dc.workspace_id = :workspace_id
              AND d.status = 'ready'
              AND d.archived_at IS NULL
              AND lower(dc.text) LIKE :pattern ESCAPE '\\'
            ORDER BY dc.chunk_index ASC
            LIMIT :limit
            """
        ),
        {
            "workspace_id": workspace_id,
            "pattern": f"%{escaped}%",
            "limit": limit,
        },
    ).all()
    hits: list[LexicalHit] = []
    for row in rows:
        haystack = str(row.text).casefold()
        occurrences = haystack.count(normalized)
        hits.append(LexicalHit(chunk_id=str(row.chunk_id), score=float(max(1, occurrences))))
    hits.sort(key=lambda item: item.score, reverse=True)
    return hits
