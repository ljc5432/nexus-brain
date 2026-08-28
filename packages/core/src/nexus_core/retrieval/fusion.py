from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class FusionCandidate:
    chunk_id: str
    fusion_score: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)


def reciprocal_rank_fusion(
    rankings: dict[str, list[str]],
    *,
    rank_constant: int = 60,
) -> list[FusionCandidate]:
    if rank_constant < 1:
        raise ValueError("rank_constant must be positive")

    candidates: dict[str, FusionCandidate] = {}
    for channel, chunk_ids in rankings.items():
        seen: set[str] = set()
        for rank, chunk_id in enumerate(chunk_ids, start=1):
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            candidate = candidates.setdefault(chunk_id, FusionCandidate(chunk_id=chunk_id))
            candidate.ranks[channel] = rank
            candidate.fusion_score += 1.0 / (rank_constant + rank)

    return sorted(
        candidates.values(),
        key=lambda item: (-item.fusion_score, min(item.ranks.values()), item.chunk_id),
    )
