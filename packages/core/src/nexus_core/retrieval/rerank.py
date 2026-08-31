from __future__ import annotations

import math
import re
import statistics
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
    """Candidate-level raw-evidence reranker with deterministic V1 tie stability.

    EXP4.0/4.1 showed that a relevant candidate can be strongly supported by either dense or
    lexical retrieval while the other channel is weak. Averaging or applying one query-global
    channel weight suppresses that evidence. The production scorer therefore:

    - robust-normalizes raw dense and lexical scores independently inside the candidate pool;
    - uses the stronger normalized channel as the candidate's primary evidence;
    - treats a missing channel as zero evidence rather than neutral evidence;
    - uses the former deterministic-hybrid-v1 ordering only when primary evidence is exactly tied.

    There are no learned weights, query categories, benchmark identifiers, or model calls.
    """

    reranker_id = "candidate-best-channel-v1"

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

        v1_scores = _legacy_v1_scores(query, candidates)
        v1_rank = {
            original_rank: rank
            for rank, (_, original_rank, _) in enumerate(
                sorted(
                    v1_scores,
                    key=lambda item: (-item[0], item[1], item[2].chunk_id),
                ),
                start=1,
            )
        }

        dense_evidence = _robust_normalize(
            {
                original_rank: candidate.dense_score
                for original_rank, candidate in enumerate(candidates, start=1)
                if candidate.dense_score is not None
            }
        )
        lexical_evidence = _robust_normalize(
            {
                original_rank: candidate.lexical_score
                for original_rank, candidate in enumerate(candidates, start=1)
                if candidate.lexical_score is not None
            }
        )

        scored: list[tuple[float, int, int, RetrievedChunk]] = []
        for original_rank, candidate in enumerate(candidates, start=1):
            score = max(
                dense_evidence.get(original_rank, 0.0),
                lexical_evidence.get(original_rank, 0.0),
            )
            scored.append((score, v1_rank[original_rank], original_rank, candidate))

        scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3].chunk_id))
        return [
            candidate.model_copy(update={"rerank_score": score, "final_rank": rank})
            for rank, (score, _, _, candidate) in enumerate(scored, start=1)
        ]


def _legacy_v1_scores(
    query: str,
    candidates: list[RetrievedChunk],
) -> list[tuple[float, int, RetrievedChunk]]:
    """Reconstruct the frozen deterministic-hybrid-v1 order for exact-score tie stability."""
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
        if dense_available:
            score = (
                0.50 * dense_signal
                + 0.10 * lexical_signal
                + 0.15 * prior_signal
                + 0.17 * evidence_signal
                + 0.08 * identifier_signal
            )
        else:
            score = (
                0.40 * lexical_signal
                + 0.25 * prior_signal
                + 0.25 * evidence_signal
                + 0.10 * identifier_signal
            )
        scored.append((score, original_rank, candidate))
    return scored


def _robust_normalize(scores: dict[int, float]) -> dict[int, float]:
    """Parameter-free robust normalization used by the frozen EXP4.1 replay."""
    if not scores:
        return {}

    epsilon = 1e-12
    values = list(scores.values())
    median = statistics.median(values)
    mad = statistics.median(abs(value - median) for value in values)
    if mad <= epsilon:
        minimum = min(values)
        maximum = max(values)
        span = maximum - minimum
        if span <= epsilon:
            return {key: 1.0 for key in scores}
        return {key: (value - minimum) / span for key, value in scores.items()}

    scale = 1.4826 * mad
    normalized: dict[int, float] = {}
    for key, value in scores.items():
        z_score = (value - median) / scale
        clipped = max(-3.0, min(3.0, z_score))
        normalized[key] = (clipped + 3.0) / 6.0
    return normalized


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
