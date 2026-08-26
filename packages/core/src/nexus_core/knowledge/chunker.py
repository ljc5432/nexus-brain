from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TextChunk:
    index: int
    text: str


def chunk_text(text: str, *, chunk_size: int, overlap: int) -> list[TextChunk]:
    """Create deterministic character chunks while preferring natural breakpoints."""

    if chunk_size < 200:
        raise ValueError("chunk_size must be at least 200 characters")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")

    chunks: list[TextChunk] = []
    start = 0
    text_length = len(text)
    while start < text_length:
        hard_end = min(start + chunk_size, text_length)
        end = hard_end
        if hard_end < text_length:
            search_start = start + max(chunk_size // 2, 1)
            candidates = [
                text.rfind("\n\n", search_start, hard_end),
                text.rfind("\n", search_start, hard_end),
                text.rfind(". ", search_start, hard_end),
                text.rfind("。", search_start, hard_end),
                text.rfind(" ", search_start, hard_end),
            ]
            breakpoint = max(candidates)
            if breakpoint > start:
                end = breakpoint + (1 if text[breakpoint : breakpoint + 1] == "。" else 0)

        piece = text[start:end].strip()
        if piece:
            chunks.append(TextChunk(index=len(chunks), text=piece))
        if end >= text_length:
            break
        next_start = max(end - overlap, start + 1)
        start = next_start

    return chunks
