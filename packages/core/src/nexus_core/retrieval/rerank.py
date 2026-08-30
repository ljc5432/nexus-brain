from __future__ import annotations

import math
import re
from collections import Counter
from typing import Protocol

from nexus_core.retrieval.schemas import RetrievedChunk

_ASCII_TERM = re.compile(r"[A-Za-z][A-Za-z0-9_./:-]{1,}|\d{2,}")
_CJK_SEQUENCE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")


class Reranker(Protocol):
    reranker_id: str

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
    ) -> list[RetrievedChunk]: ...


class IdentityReranker:
    """Stable adapter seam for experiments that need the original pure-RRF ordering."""

    reranker_id = "identity-v1"

    async def rerank(self, query: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        del query
        return [
            candidate.model_copy(
                update={"rerank_score": candidate.fusion_score, "final_rank": rank}
            )
            for rank, candidate in enumerate(candidates, start=1)
        ]


class DeterministicHybridReranker:
    """Query-aware deterministic reranker for the fused dense/lexical candidate pool.

    The S5A baseline used pure RRF with ``k=60``. That is intentionally conservative, but it
    heavily flattens rank differences: a dense rank-1 candidate can be buried by mediocre items
    merely because they occur in both channels. This reranker keeps RRF as a prior and adds only
    deterministic signals already available inside the retrieval boundary:

    - dense and lexical rank quality;
    - candidate-local query-term evidence with IDF weighting;
    - a stronger exact-identifier signal for terms such as G2N, DDPM, AUC/AP/F1, model names,
      table labels, and numeric identifiers.

    No model call, external knowledge, workspace mutation, or benchmark-specific identifier is
    used. The scorer is therefore reproducible and safe for offline evaluation/release gating.
    """

    reranker_id = "deterministic-hybrid-v1"

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
    ) -> list[RetrievedChunk]:
        if len(candidates) < 2:
            return [
                candidate.model_copy(update={"rerank_score": 1.0, "final_rank": rank})
                for rank, candidate in enumerate(candidates, start=1)
            ]

        query_terms = _query_terms(query)
        identifier_terms = _query_identifiers(query)
        haystacks = [_candidate_text(candidate) for candidate in candidates]
        document_frequency = _document_frequency(query_terms, haystacks)
        total_query_weight = sum(
            _term_weight(term, document_frequency, len(candidates)) for term in query_terms
        )
        total_identifier_weight = sum(
            _term_weight(term, document_frequency, len(candidates)) for term in identifier_terms
        )

        dense_available = any(item.dense_rank is not None for item in candidates)
        scored: list[tuple[float, int, RetrievedChunk]] = []
        for original_rank, (candidate, haystack) in enumerate(
            zip(candidates, haystacks, strict=True),
            start=1,
        ):
            dense_signal = _rank_signal(candidate.dense_rank)
            lexical_signal = _rank_signal(candidate.lexical_rank)
            prior_signal = _rank_signal(original_rank)
            evidence_signal = _coverage_score(
                query_terms,
                haystack,
                document_frequency,
                len(candidates),
                total_query_weight,
            )
            identifier_signal = _coverage_score(
                identifier_terms,
                haystack,
                document_frequency,
                len(candidates),
                total_identifier_weight,
            )

            # Dense relevance is the strongest semantic signal. Lexical rank and exact-term
            # evidence recover identifier/table queries. The original fused order remains a
            # conservative prior so already-good rank-1 cases are difficult to dislodge without
            # stronger direct evidence.
            if dense_available:
                score = (
                    0.50 * dense_signal
                    + 0.10 * lexical_signal
                    + 0.15 * prior_signal
                    + 0.17 * evidence_signal
                    + 0.08 * identifier_signal
                )
            else:
                # Preserve useful lexical-only degradation when Qdrant is unavailable.
                score = (
                    0.40 * lexical_signal
                    + 0.25 * prior_signal
                    + 0.25 * evidence_signal
                    + 0.10 * identifier_signal
                )
            scored.append((score, original_rank, candidate))

        scored.sort(key=lambda item: (-item[0], item[1], item[2].chunk_id))
        return [
            candidate.model_copy(update={"rerank_score": score, "final_rank": rank})
            for rank, (score, _, candidate) in enumerate(scored, start=1)
        ]


def _candidate_text(candidate: RetrievedChunk) -> str:
    parts = [candidate.text]
    parts.extend(candidate.heading_path)
    parts.extend(candidate.sheets)
    parts.extend(candidate.cell_ranges)
    return "\n".join(parts).casefold()


def _query_terms(query: str) -> tuple[str, ...]:
    terms: list[str] = []
    seen: set[str] = set()

    for match in _ASCII_TERM.finditer(query):
        term = match.group(0).casefold()
        if term not in seen:
            seen.add(term)
            terms.append(term)

    # Trigrams align with the existing SQLite FTS5 tokenizer and avoid introducing a second CJK
    # segmentation policy. Two-character tails are intentionally ignored because they are noisy.
    for match in _CJK_SEQUENCE.finditer(query):
        value = match.group(0)
        if len(value) < 3:
            continue
        for index in range(len(value) - 2):
            term = value[index : index + 3].casefold()
            if term not in seen:
                seen.add(term)
                terms.append(term)

    return tuple(terms)


def _query_identifiers(query: str) -> set[str]:
    identifiers: set[str] = set()
    for match in _ASCII_TERM.finditer(query):
        raw = match.group(0)
        has_upper = any(char.isupper() for char in raw)
        has_lower = any(char.islower() for char in raw)
        has_marker = any(char.isdigit() or char in "_./:-" for char in raw)
        if has_marker or raw.isupper() or (has_upper and has_lower):
            identifiers.add(raw.casefold())
    return identifiers


def _document_frequency(terms: tuple[str, ...] | set[str], haystacks: list[str]) -> Counter[str]:
    frequency: Counter[str] = Counter()
    for term in terms:
        frequency[term] = sum(1 for haystack in haystacks if term in haystack)
    return frequency


def _term_weight(term: str, frequency: Counter[str], candidate_count: int) -> float:
    # Candidate-local IDF rewards discriminative query terms without relying on global corpus
    # statistics or a new index. Identifiers receive a modest additional weight.
    df = frequency.get(term, 0)
    idf = math.log((candidate_count + 1) / (df + 1)) + 1.0
    return idf


def _coverage_score(
    terms: tuple[str, ...] | set[str],
    haystack: str,
    frequency: Counter[str],
    candidate_count: int,
    total_weight: float,
) -> float:
    if not terms or total_weight <= 0.0:
        return 0.0
    matched = sum(
        _term_weight(term, frequency, candidate_count) for term in terms if term in haystack
    )
    return min(1.0, matched / total_weight)


def _rank_signal(rank: int | None) -> float:
    if rank is None or rank < 1:
        return 0.0
    return 1.0 / math.sqrt(float(rank))
