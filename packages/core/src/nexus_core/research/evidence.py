from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, cast
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.research.repository import ResearchEvidenceRepository
from nexus_core.retrieval.schemas import RetrievedChunk
from nexus_core.storage.models import (
    DocumentChunkModel,
    DocumentModel,
    ResearchEvidenceItemModel,
    ResearchEvidenceLinkModel,
    ResearchRunModel,
    ResearchSubQuestionModel,
    utc_now,
)

_NEAR_DUPLICATE_RATIO = 0.88
_STRUCTURAL_DUPLICATE_RATIO = 0.70


@dataclass(frozen=True, slots=True)
class EvidenceIngestResult:
    evidence_ids: list[str]
    created_count: int
    reused_count: int
    merged_count: int


def normalize_evidence_text(text: str) -> str:
    """Return the deterministic content form used only for run-local evidence deduplication."""

    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(normalized.split())


def evidence_fingerprint(text: str) -> str:
    return hashlib.sha256(normalize_evidence_text(text).encode("utf-8")).hexdigest()


class ResearchEvidenceNormalizer:
    """Normalize retrieval hits into canonical, run-local Workspace evidence.

    This is deliberately deterministic. It never calls an LLM or embedding model. Exact chunk and
    fingerprint matches are reused first; conservative structural/adjacent comparisons handle
    near-duplicate chunks without collapsing ordinary overlapping chunk windows.
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        self.evidence = ResearchEvidenceRepository(session)

    def ingest_hits(
        self,
        *,
        run_id: str,
        sub_question_id: str,
        hits: list[RetrievedChunk],
    ) -> EvidenceIngestResult:
        run = self.session.get(ResearchRunModel, run_id)
        question = self.session.get(ResearchSubQuestionModel, sub_question_id)
        if run is None:
            raise ApiError(
                code="RESEARCH_RUN_NOT_FOUND",
                message="The research run no longer exists.",
                status_code=404,
            )
        if question is None or question.run_id != run_id:
            raise ApiError(
                code="RESEARCH_SUBQUESTION_NOT_FOUND",
                message="The research sub-question does not belong to this run.",
                status_code=404,
            )

        evidence_ids: list[str] = []
        created_count = 0
        reused_count = 0
        merged_count = 0

        for hit in hits:
            allowed = (
                None
                if run.allowed_document_ids_json is None
                else json.loads(run.allowed_document_ids_json)
            )
            if run.contract_version >= 2 and allowed is not None and hit.document_id not in allowed:
                raise ApiError(
                    code="RESEARCH_DOCUMENT_SCOPE_INVALID",
                    message="Retrieved evidence crossed the selected research document scope.",
                    status_code=409,
                )
            if hit.workspace_id != run.workspace_id:
                raise ApiError(
                    code="RESEARCH_WORKSPACE_ISOLATION_VIOLATION",
                    message="Retrieved evidence crossed the research workspace boundary.",
                    status_code=409,
                )

            document = self.session.get(DocumentModel, hit.document_id)
            chunk = self.session.get(DocumentChunkModel, hit.chunk_id)
            if (
                document is None
                or chunk is None
                or document.workspace_id != run.workspace_id
                or chunk.workspace_id != run.workspace_id
                or chunk.document_id != document.id
                or chunk.chunk_index != hit.chunk_index
                or chunk.text != hit.text
                or document.status != "ready"
                or document.archived_at is not None
            ):
                raise ApiError(
                    code="RESEARCH_EVIDENCE_SOURCE_INVALID",
                    message=(
                        "Retrieved evidence does not reference an active workspace source chunk."
                    ),
                    status_code=409,
                )

            fingerprint = evidence_fingerprint(hit.text)
            canonical, merge_reason = self._find_canonical(run_id, hit, fingerprint)
            if canonical is None:
                canonical = self._create_evidence(
                    run_id=run_id,
                    workspace_id=run.workspace_id,
                    document=document,
                    hit=hit,
                    fingerprint=fingerprint,
                )
                created_count += 1
            else:
                reused_count += 1
                if canonical.chunk_id != hit.chunk_id:
                    merged_count += 1
                    self._merge_source_metadata(canonical, hit, reason=merge_reason or "duplicate")

            self._upsert_link(
                sub_question_id=sub_question_id,
                evidence_id=canonical.id,
                hit=hit,
            )
            if canonical.id not in evidence_ids:
                evidence_ids.append(canonical.id)

        return EvidenceIngestResult(
            evidence_ids=evidence_ids,
            created_count=created_count,
            reused_count=reused_count,
            merged_count=merged_count,
        )

    def _find_canonical(
        self,
        run_id: str,
        hit: RetrievedChunk,
        fingerprint: str,
    ) -> tuple[ResearchEvidenceItemModel | None, str | None]:
        exact = self.evidence.get_by_chunk(run_id, hit.chunk_id)
        if exact is not None:
            return exact, "same_chunk"

        same_content = self.evidence.get_by_fingerprint(run_id, hit.document_id, fingerprint)
        if same_content is not None:
            return same_content, "same_fingerprint"

        incoming = normalize_evidence_text(hit.text)
        incoming_elements = set(hit.element_ids)
        for candidate in self.evidence.list_for_document(run_id, hit.document_id):
            candidate_metadata = _load_metadata(candidate.source_metadata_json)
            candidate_elements = set(_string_list(candidate_metadata.get("element_ids")))
            element_overlap = bool(incoming_elements.intersection(candidate_elements))
            adjacent = abs(candidate.chunk_index - hit.chunk_index) <= 1
            same_parent = bool(hit.parent_key and candidate.parent_key == hit.parent_key)
            if not (element_overlap or adjacent or same_parent):
                continue

            ratio = SequenceMatcher(
                None,
                normalize_evidence_text(candidate.excerpt),
                incoming,
                autojunk=False,
            ).ratio()
            if element_overlap and ratio >= _STRUCTURAL_DUPLICATE_RATIO:
                return candidate, "same_structure_element"
            if adjacent and ratio >= _NEAR_DUPLICATE_RATIO:
                return candidate, "adjacent_near_duplicate"
            if same_parent and ratio >= 0.92:
                return candidate, "same_parent_near_duplicate"

        return None, None

    def _create_evidence(
        self,
        *,
        run_id: str,
        workspace_id: str,
        document: DocumentModel,
        hit: RetrievedChunk,
        fingerprint: str,
    ) -> ResearchEvidenceItemModel:
        metadata = _source_metadata(hit)
        evidence = ResearchEvidenceItemModel(
            id=str(uuid4()),
            run_id=run_id,
            workspace_id=workspace_id,
            document_id=hit.document_id,
            document_title_snapshot=document.title,
            chunk_id=hit.chunk_id,
            chunk_index=hit.chunk_index,
            page=hit.pages[0] if hit.pages else None,
            element_id=hit.element_ids[0] if hit.element_ids else None,
            parent_key=hit.parent_key,
            excerpt=hit.text,
            normalized_fingerprint=fingerprint,
            source_metadata_json=json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            created_at=utc_now(),
        )
        self.evidence.add_evidence(evidence)
        self.session.flush()
        return evidence

    def _merge_source_metadata(
        self,
        canonical: ResearchEvidenceItemModel,
        hit: RetrievedChunk,
        *,
        reason: str,
    ) -> None:
        metadata = _load_metadata(canonical.source_metadata_json)
        incoming = _source_metadata(hit)
        for key in (
            "pages",
            "sheets",
            "cell_ranges",
            "heading_path",
            "element_ids",
            "merged_chunk_ids",
        ):
            metadata[key] = _ordered_union(
                _string_or_int_list(metadata.get(key)),
                _string_or_int_list(incoming.get(key)),
            )
        reasons = _string_list(metadata.get("dedup_reasons"))
        if reason not in reasons:
            reasons.append(reason)
        metadata["dedup_reasons"] = reasons
        canonical.source_metadata_json = json.dumps(
            metadata,
            ensure_ascii=False,
            sort_keys=True,
        )

    def _upsert_link(
        self,
        *,
        sub_question_id: str,
        evidence_id: str,
        hit: RetrievedChunk,
    ) -> None:
        link = self.evidence.get_link(sub_question_id, evidence_id)
        if link is None:
            link = ResearchEvidenceLinkModel(
                id=str(uuid4()),
                sub_question_id=sub_question_id,
                evidence_id=evidence_id,
                final_rank=hit.final_rank,
                dense_score=hit.dense_score,
                lexical_score=hit.lexical_score,
                fusion_score=hit.fusion_score,
                rerank_score=hit.rerank_score,
            )
            self.evidence.add_link(link)
            self.session.flush()
            return

        # A resumed/retried retrieval is idempotent; retain the best observed rank/scores.
        if hit.final_rank is not None and (
            link.final_rank is None or hit.final_rank < link.final_rank
        ):
            link.final_rank = hit.final_rank
        link.dense_score = _max_optional(link.dense_score, hit.dense_score)
        link.lexical_score = _max_optional(link.lexical_score, hit.lexical_score)
        link.fusion_score = _max_optional(link.fusion_score, hit.fusion_score)
        link.rerank_score = _max_optional(link.rerank_score, hit.rerank_score)


def _source_metadata(hit: RetrievedChunk) -> dict[str, Any]:
    return {
        "pages": list(hit.pages),
        "sheets": list(hit.sheets),
        "cell_ranges": list(hit.cell_ranges),
        "heading_path": list(hit.heading_path),
        "element_ids": list(hit.element_ids),
        "parent_key": hit.parent_key,
        "merged_chunk_ids": [hit.chunk_id],
        "dedup_reasons": [],
    }


def _load_metadata(value: str | None) -> dict[str, Any]:
    if value is None:
        return {}
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return cast(dict[str, Any], loaded) if isinstance(loaded, dict) else {}


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, (str, int))]


def _string_or_int_list(value: Any) -> list[str | int]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, (str, int)) and not isinstance(item, bool)]


def _ordered_union(left: list[str | int], right: list[str | int]) -> list[str | int]:
    merged: list[str | int] = []
    seen: set[str] = set()
    for item in [*left, *right]:
        marker = f"{type(item).__name__}:{item}"
        if marker in seen:
            continue
        seen.add(marker)
        merged.append(item)
    return merged


def _max_optional(left: float | None, right: float | None) -> float | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)
