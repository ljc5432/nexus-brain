from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.knowledge.repository import DocumentChunkRepository
from nexus_core.research.evidence import ResearchEvidenceNormalizer
from nexus_core.research.repository import ResearchEvidenceRepository
from nexus_core.retrieval.schemas import RetrievedChunk
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchRunModel,
)


@dataclass(frozen=True, slots=True)
class LedgerEvidenceContext:
    evidence: list[dict[str, Any]]
    metadata: dict[str, Any]


def evidence_metadata(item: ResearchEvidenceItemModel) -> dict[str, Any]:
    return _metadata(item.source_metadata_json)


def build_ledger_context(
    session: Session,
    *,
    run: ResearchRunModel,
    seeds: list[ResearchEvidenceItemModel],
    links: list[ResearchEvidenceLinkModel],
    max_items: int,
    max_excerpt_chars: int,
    max_total_chars: int,
) -> LedgerEvidenceContext:
    """Keep a bounded, source-addressable local context around ranked evidence.

    Each adjacent chunk is normalized into its own canonical evidence record before it can
    be cited. Document and sub-question representatives are reserved before expansion so
    neighborhoods cannot crowd other papers out. Incomplete neighborhoods are explicit;
    recovered-only evidence never becomes a new expansion seed on retries.
    """

    chunks = DocumentChunkRepository(session)
    evidence_repo = ResearchEvidenceRepository(session)
    normalizer = ResearchEvidenceNormalizer(session)
    original_ids = {item.id for item in evidence_repo.list_for_run(run.id)}
    question_ids_by_evidence: dict[str, list[str]] = {}
    for link in links:
        questions = question_ids_by_evidence.setdefault(link.evidence_id, [])
        if link.sub_question_id not in questions:
            questions.append(link.sub_question_id)

    representative_ids: set[str] = set()
    represented_documents: set[str] = set()
    represented_questions: set[str] = set()
    for seed in seeds:
        if seed.document_id not in represented_documents:
            representative_ids.add(seed.id)
            represented_documents.add(seed.document_id)
            represented_questions.update(question_ids_by_evidence.get(seed.id, []))
    for seed in seeds:
        if set(question_ids_by_evidence.get(seed.id, [])) - represented_questions:
            representative_ids.add(seed.id)
            represented_questions.update(question_ids_by_evidence.get(seed.id, []))

    # Share the character budget fairly if the representative chunks alone are large.
    # Every selected document still receives a source-addressable excerpt, marked when cut.
    representatives = [seed for seed in seeds if seed.id in representative_ids][:max_items]
    representative_excerpt_limit = min(
        max_excerpt_chars, max_total_chars // max(1, len(representatives))
    )
    selected = {seed.id: seed for seed in representatives}
    excerpt_limits = {seed.id: representative_excerpt_limit for seed in representatives}
    origins: dict[str, list[str]] = {}
    selected_seeds = set(selected)
    missing_context: dict[str, list[str]] = {}
    total_chars = sum(
        min(len(seed.excerpt), representative_excerpt_limit) for seed in representatives
    )
    skipped_seed_count = 0
    deduplicated_neighbor_count = 0

    for seed in seeds:
        source = _require_source(session, run, seed)
        source_metadata = _metadata(source.metadata_json)
        parent_key = source_metadata.get("parent_key")
        neighborhood = [source]
        question_ids = question_ids_by_evidence.get(seed.id, [])
        # Missing structural metadata is not evidence that arbitrary adjacent chunks belong
        # to the same section. Legacy evidence remains usable without unsafe expansion.
        if isinstance(parent_key, str) and parent_key and question_ids:
            neighborhood = [
                chunk
                for chunk in chunks.neighbors(
                    source.document_id, chunk_index=source.chunk_index, window=1
                )
                if _metadata(chunk.metadata_json).get("parent_key") == parent_key
            ]

        new_chunks = [
            chunk
            for chunk in neighborhood
            if not any(item.chunk_id == chunk.id for item in selected.values())
        ]
        projected_chars = sum(min(len(chunk.text), max_excerpt_chars) for chunk in new_chunks)
        if (
            len(selected) + len(new_chunks) > max_items
            or total_chars + projected_chars > max_total_chars
        ):
            if seed.id not in selected:
                skipped_seed_count += 1
            else:
                missing_context[seed.id] = [chunk.id for chunk in new_chunks]
            continue

        bundle: list[ResearchEvidenceItemModel] = []
        for chunk in neighborhood:
            if chunk.id == source.id:
                canonical = seed
            else:
                hit = _context_hit(chunk)
                canonical_id: str | None = None
                for question_id in question_ids:
                    ingested = normalizer.ingest_hits(
                        run_id=run.id,
                        sub_question_id=question_id,
                        hits=[hit],
                    )
                    canonical_id = ingested.evidence_ids[0]
                assert canonical_id is not None
                resolved = session.get(ResearchEvidenceItemModel, canonical_id)
                assert resolved is not None
                canonical = resolved
                if canonical.chunk_id != chunk.id:
                    # Preserve normalizer deduplication, but never label a different chunk's
                    # text as this neighbor. The canonical excerpt remains the cited source.
                    deduplicated_neighbor_count += 1
                metadata = evidence_metadata(canonical)
                context_origins = _strings(metadata.get("ledger_context_origins"))
                if seed.id not in context_origins:
                    context_origins.append(seed.id)
                metadata["ledger_context_origins"] = context_origins
                if canonical.id not in original_ids:
                    metadata["ledger_context_only"] = True
                canonical.source_metadata_json = json.dumps(
                    metadata, ensure_ascii=False, sort_keys=True
                )
                if canonical.id != seed.id:
                    context_for = origins.setdefault(canonical.id, [])
                    if seed.id not in context_for:
                        context_for.append(seed.id)
            if canonical.id not in {item.id for item in bundle}:
                bundle.append(canonical)

        # Deduplication can resolve to another, longer canonical chunk. Recheck the actual
        # payload budget after normalization rather than relying on the estimate alone.
        additions = [item for item in bundle if item.id not in selected]
        added_chars = sum(min(len(item.excerpt), max_excerpt_chars) for item in additions)
        if (
            len(selected) + len(additions) > max_items
            or total_chars + added_chars > max_total_chars
        ):
            if seed.id not in selected:
                skipped_seed_count += 1
            else:
                visible_chunks = {item.chunk_id for item in selected.values()}
                missing_context[seed.id] = [
                    chunk.id for chunk in neighborhood if chunk.id not in visible_chunks
                ]
            continue
        for item in additions:
            selected[item.id] = item
            excerpt_limits[item.id] = max_excerpt_chars
        total_chars += added_chars
        selected_seeds.add(seed.id)
        visible_chunks = {item.chunk_id for item in selected.values()}
        missing_context[seed.id] = [
            chunk.id for chunk in neighborhood if chunk.id not in visible_chunks
        ]

    visible_chunks = {item.chunk_id for item in selected.values()}
    missing_context = {
        evidence_id: [chunk_id for chunk_id in chunk_ids if chunk_id not in visible_chunks]
        for evidence_id, chunk_ids in missing_context.items()
    }
    payload = [
        {
            "evidence_id": item.id,
            "document_id": item.document_id,
            "document_title": item.document_title_snapshot,
            "chunk_id": item.chunk_id,
            "chunk_index": item.chunk_index,
            "parent_key": item.parent_key,
            "page": item.page,
            "element_id": item.element_id,
            "context_for_evidence_ids": [
                evidence_id for evidence_id in origins.get(item.id, []) if evidence_id in selected
            ],
            "context_complete": not missing_context.get(item.id),
            "missing_context_chunk_ids": missing_context.get(item.id, []),
            "excerpt": item.excerpt[: excerpt_limits[item.id]],
            "excerpt_original_chars": len(item.excerpt),
            "excerpt_truncated": len(item.excerpt) > excerpt_limits[item.id],
        }
        for item in selected.values()
    ]
    return LedgerEvidenceContext(
        evidence=payload,
        metadata={
            "candidate_seed_count": len(seeds),
            "representative_seed_count": len(representatives),
            "selected_seed_count": len(selected_seeds),
            "skipped_seed_count": skipped_seed_count,
            "selected_evidence_count": len(payload),
            "context_neighbor_count": sum(
                bool(item["context_for_evidence_ids"]) for item in payload
            ),
            "deduplicated_neighbor_count": deduplicated_neighbor_count,
            "excerpt_chars": total_chars,
            "truncated_evidence_count": sum(item["excerpt_truncated"] for item in payload),
            "incomplete_context_seed_count": sum(bool(value) for value in missing_context.values()),
            "candidate_document_count": len({seed.document_id for seed in seeds}),
            "selected_document_count": len({item.document_id for item in selected.values()}),
            "neighbor_window": 1,
            "max_evidence_items": max_items,
            "max_excerpt_chars": max_excerpt_chars,
            "max_total_excerpt_chars": max_total_chars,
        },
    )


def _require_source(
    session: Session, run: ResearchRunModel, item: ResearchEvidenceItemModel
) -> DocumentChunkModel:
    document = session.get(DocumentModel, item.document_id)
    chunk = session.get(DocumentChunkModel, item.chunk_id)
    if (
        item.run_id != run.id
        or item.workspace_id != run.workspace_id
        or document is None
        or chunk is None
        or document.workspace_id != run.workspace_id
        or chunk.workspace_id != run.workspace_id
        or chunk.document_id != document.id
        or chunk.chunk_index != item.chunk_index
        or chunk.text != item.excerpt
        or document.status != "ready"
        or document.archived_at is not None
    ):
        raise ApiError(
            code="RESEARCH_EVIDENCE_SOURCE_INVALID",
            message=(
                "Research ledger evidence no longer references an active workspace source chunk."
            ),
            status_code=409,
        )
    return chunk


def _context_hit(chunk: DocumentChunkModel) -> RetrievedChunk:
    metadata = _metadata(chunk.metadata_json)
    return RetrievedChunk(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        workspace_id=chunk.workspace_id,
        chunk_index=chunk.chunk_index,
        text=chunk.text,
        char_count=len(chunk.text),
        pages=[item for item in metadata.get("pages", []) if isinstance(item, int)]
        if isinstance(metadata.get("pages"), list)
        else [],
        sheets=_strings(metadata.get("sheets")),
        cell_ranges=_strings(metadata.get("cell_ranges")),
        heading_path=_strings(metadata.get("heading_path")),
        element_ids=_strings(metadata.get("element_ids")),
        parent_key=metadata.get("parent_key")
        if isinstance(metadata.get("parent_key"), str)
        else None,
        # Context adjacency is not a relevance score. A real retrieved rank always wins.
        final_rank=1_000_000,
        fusion_score=0.0,
        rerank_score=0.0,
    )


def _metadata(value: str | None) -> dict[str, Any]:
    try:
        payload = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
