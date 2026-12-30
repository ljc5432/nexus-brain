from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from nexus_core.knowledge.repository import DocumentChunkRepository, DocumentRepository
from nexus_core.retrieval.schemas import RetrievalResponse

_CITATION_RE = re.compile(r"\[S(\d+)\]")


@dataclass(frozen=True, slots=True)
class CitationSource:
    ordinal: int
    label: str
    document_id: str
    document_title: str
    chunk_id: str
    chunk_index: int
    page: int | None
    element_id: str | None
    excerpt: str
    text: str


def build_citation_sources_for_strategy(
    session: Session,
    retrieval: RetrievalResponse,
    *,
    strategy: Literal["basic", "strong"],
) -> list[CitationSource]:
    """Keep the retrieval strategy's evidence budget through prompt construction."""
    return build_citation_sources(session, retrieval, max_sources=24 if strategy == "strong" else 8)


def build_citation_sources(
    session: Session,
    retrieval: RetrievalResponse,
    *,
    max_sources: int = 8,
) -> list[CitationSource]:
    """Convert assembled context passages into stable, validated citation candidates."""

    documents = DocumentRepository(session)
    chunks = DocumentChunkRepository(session)
    sources: list[CitationSource] = []
    seen_chunks: set[str] = set()

    hit_by_id = {hit.chunk_id: hit for hit in retrieval.hits}
    for passage in retrieval.context.passages:
        if len(sources) >= max_sources:
            break
        chunk_id = passage.primary_chunk_id
        if chunk_id in seen_chunks:
            continue
        chunk = chunks.get(chunk_id)
        if (
            chunk is None
            or chunk.workspace_id != retrieval.workspace_id
            or chunk.document_id != passage.document_id
        ):
            continue
        document = documents.get(chunk.document_id)
        if (
            document is None
            or document.workspace_id != retrieval.workspace_id
            or document.archived_at is not None
            or document.status != "ready"
        ):
            continue

        hit = hit_by_id.get(chunk_id)
        pages = passage.pages or (hit.pages if hit is not None else [])
        element_ids = hit.element_ids if hit is not None else []
        page = pages[0] if pages else None
        element_id = element_ids[0] if element_ids else None

        # The primary chunk is the citation anchor. The full passage remains prompt context so the
        # model can use neighbor/parent recovery without falsely binding a citation to every
        # neighbor.
        excerpt = " ".join(chunk.text.split())
        if len(excerpt) > 320:
            excerpt = f"{excerpt[:317]}..."

        ordinal = len(sources) + 1
        sources.append(
            CitationSource(
                ordinal=ordinal,
                label=f"S{ordinal}",
                document_id=document.id,
                document_title=document.title,
                chunk_id=chunk.id,
                chunk_index=chunk.chunk_index,
                page=page,
                element_id=element_id,
                excerpt=excerpt,
                text=passage.text,
            )
        )
        seen_chunks.add(chunk_id)
    return sources


def validate_answer_citations(
    answer: str,
    sources: list[CitationSource],
    *,
    require_workspace_source: bool,
) -> tuple[str, list[CitationSource]]:
    """Remove invented source markers and return only citations actually used by the answer."""

    source_by_ordinal = {source.ordinal: source for source in sources}
    used_ordinals: list[int] = []

    def replace(match: re.Match[str]) -> str:
        ordinal = int(match.group(1))
        if ordinal not in source_by_ordinal:
            return ""
        if ordinal not in used_ordinals:
            used_ordinals.append(ordinal)
        return f"[S{ordinal}]"

    normalized = _CITATION_RE.sub(replace, answer).strip()
    if require_workspace_source and sources and not used_ordinals:
        # A generated grounded answer without any marker is not allowed to silently look sourced.
        # Attach the highest-ranked validated source as an explicit source footer.
        normalized = f"{normalized}\n\n来源\uff1a[S1]".strip()
        used_ordinals.append(1)

    return normalized, [source_by_ordinal[ordinal] for ordinal in used_ordinals]
