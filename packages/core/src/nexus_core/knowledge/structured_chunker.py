from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from statistics import mean

from nexus_core.knowledge.chunker import chunk_text
from nexus_core.knowledge.document_ir import DocumentElement, DocumentIR, ElementKind

CHUNK_PLAN_SCHEMA_VERSION = "nexus-chunk-plan/v1"
STRUCTURE_AWARE_CHUNKER_ID = "structure-aware-v2"
_ATOMIC_KINDS = {
    ElementKind.TABLE,
    ElementKind.FORMULA,
    ElementKind.IMAGE,
    ElementKind.CHART,
    ElementKind.CODE,
}


@dataclass(frozen=True, slots=True)
class ChunkProvenance:
    element_ids: tuple[str, ...]
    element_orders: tuple[int, ...]
    element_kinds: tuple[str, ...]
    pages: tuple[int, ...]
    sheets: tuple[str, ...]
    cell_ranges: tuple[str, ...]
    start_line: int | None
    end_line: int | None
    heading_path: tuple[str, ...]
    context_element_ids: tuple[str, ...]
    parent_key: str
    split_element: bool = False


@dataclass(frozen=True, slots=True)
class StructuredChunk:
    index: int
    text: str
    provenance: ChunkProvenance

    @property
    def char_count(self) -> int:
        return len(self.text)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ChunkParent:
    key: str
    heading_path: tuple[str, ...]
    element_ids: tuple[str, ...]
    text: str


@dataclass(frozen=True, slots=True)
class ChunkQualityMetrics:
    chunk_count: int
    average_chars: float
    min_chars: int
    max_chars: int
    oversized_rate: float
    undersized_rate: float
    duplicate_chunk_ratio: float
    source_element_coverage: float
    heading_context_coverage: float
    split_element_count: int
    atomic_split_count: int
    heuristic_score: int
    warnings: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class ChunkPlan:
    schema_version: str
    strategy_id: str
    target_size_chars: int
    overlap_chars: int
    parents: tuple[ChunkParent, ...]
    chunks: tuple[StructuredChunk, ...]
    quality: ChunkQualityMetrics

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "strategy_id": self.strategy_id,
            "target_size_chars": self.target_size_chars,
            "overlap_chars": self.overlap_chars,
            "parents": [
                {
                    "key": parent.key,
                    "heading_path": list(parent.heading_path),
                    "element_ids": list(parent.element_ids),
                    "text": parent.text,
                }
                for parent in self.parents
            ],
            "chunks": [
                {
                    "index": chunk.index,
                    "text": chunk.text,
                    "char_count": chunk.char_count,
                    "content_hash": chunk.content_hash,
                    "provenance": {
                        "element_ids": list(chunk.provenance.element_ids),
                        "element_orders": list(chunk.provenance.element_orders),
                        "element_kinds": list(chunk.provenance.element_kinds),
                        "pages": list(chunk.provenance.pages),
                        "sheets": list(chunk.provenance.sheets),
                        "cell_ranges": list(chunk.provenance.cell_ranges),
                        "start_line": chunk.provenance.start_line,
                        "end_line": chunk.provenance.end_line,
                        "heading_path": list(chunk.provenance.heading_path),
                        "context_element_ids": list(chunk.provenance.context_element_ids),
                        "parent_key": chunk.provenance.parent_key,
                        "split_element": chunk.provenance.split_element,
                    },
                }
                for chunk in self.chunks
            ],
            "quality": {
                "chunk_count": self.quality.chunk_count,
                "average_chars": self.quality.average_chars,
                "min_chars": self.quality.min_chars,
                "max_chars": self.quality.max_chars,
                "oversized_rate": self.quality.oversized_rate,
                "undersized_rate": self.quality.undersized_rate,
                "duplicate_chunk_ratio": self.quality.duplicate_chunk_ratio,
                "source_element_coverage": self.quality.source_element_coverage,
                "heading_context_coverage": self.quality.heading_context_coverage,
                "split_element_count": self.quality.split_element_count,
                "atomic_split_count": self.quality.atomic_split_count,
                "heuristic_score": self.quality.heuristic_score,
                "warnings": list(self.quality.warnings),
            },
        }


@dataclass(slots=True)
class _Section:
    key: str
    heading_path: tuple[str, ...]
    heading_elements: tuple[DocumentElement, ...]
    elements: list[DocumentElement]


def build_chunk_plan(
    document: DocumentIR,
    *,
    chunk_size: int,
    overlap: int,
) -> ChunkPlan:
    """Build deterministic structure-aware chunks and provenance from Document IR.

    The algorithm keeps semantic elements intact where possible, flushes on section boundaries,
    repeats heading context for child chunks, and records enough provenance for later inspectors,
    citations and parent/child retrieval. Oversized single elements use the legacy deterministic
    splitter as a last-resort fallback instead of silently dropping content.
    """

    if chunk_size < 200:
        raise ValueError("chunk_size must be at least 200 characters")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")

    sections = _build_sections(document)
    chunks: list[StructuredChunk] = []
    parents: list[ChunkParent] = []

    for section in sections:
        parent_text = _render_parent(section)
        parents.append(
            ChunkParent(
                key=section.key,
                heading_path=section.heading_path,
                element_ids=tuple(element.id for element in section.elements),
                text=parent_text,
            )
        )
        chunks.extend(
            _chunk_section(
                section,
                chunk_size=chunk_size,
                overlap=overlap,
                start_index=len(chunks),
            )
        )

    quality = _quality_metrics(document, chunks, chunk_size)
    return ChunkPlan(
        schema_version=CHUNK_PLAN_SCHEMA_VERSION,
        strategy_id=STRUCTURE_AWARE_CHUNKER_ID,
        target_size_chars=chunk_size,
        overlap_chars=overlap,
        parents=tuple(parents),
        chunks=tuple(chunks),
        quality=quality,
    )


def _build_sections(document: DocumentIR) -> list[_Section]:
    sections: list[_Section] = []
    heading_stack: list[DocumentElement] = []
    current: _Section | None = None

    def ensure_section() -> _Section:
        nonlocal current
        if current is None:
            key = "root"
            current = _Section(
                key=key,
                heading_path=tuple(heading.text or "" for heading in heading_stack if heading.text),
                heading_elements=tuple(heading_stack),
                elements=[],
            )
            sections.append(current)
        return current

    for element in document.elements:
        if element.kind == ElementKind.HEADING:
            assert element.level is not None
            while heading_stack and (heading_stack[-1].level or 1) >= element.level:
                heading_stack.pop()
            heading_stack.append(element)
            current = _Section(
                key=f"section:{element.id}",
                heading_path=tuple(heading.text or "" for heading in heading_stack if heading.text),
                heading_elements=tuple(heading_stack),
                elements=[element],
            )
            sections.append(current)
            continue
        ensure_section().elements.append(element)

    return [section for section in sections if section.elements]


def _render_parent(section: _Section) -> str:
    heading_prefix = _heading_prefix(section.heading_elements)
    body_elements = [element for element in section.elements if element.kind != ElementKind.HEADING]
    return _render_candidate(heading_prefix, body_elements)


def _chunk_section(
    section: _Section,
    *,
    chunk_size: int,
    overlap: int,
    start_index: int,
) -> list[StructuredChunk]:
    heading_prefix = _heading_prefix(section.heading_elements)
    heading_ids = tuple(element.id for element in section.heading_elements)
    body_elements = [element for element in section.elements if element.kind != ElementKind.HEADING]

    if not body_elements:
        return (
            [
                StructuredChunk(
                    index=start_index,
                    text=heading_prefix,
                    provenance=_provenance(
                        section,
                        list(section.elements),
                        heading_ids=heading_ids,
                        split_element=False,
                    ),
                )
            ]
            if heading_prefix
            else []
        )

    chunks: list[StructuredChunk] = []
    buffer: list[DocumentElement] = []

    def flush() -> None:
        nonlocal buffer
        if not buffer:
            return
        chunks.append(
            _make_chunk(
                section,
                buffer,
                index=start_index + len(chunks),
                heading_prefix=heading_prefix,
                heading_ids=heading_ids,
                split_element=False,
            )
        )
        buffer = []

    for element in body_elements:
        block = DocumentIR.render_element(element)
        if not block:
            continue

        if len(block) > chunk_size:
            flush()
            chunks.extend(
                _split_large_element(
                    section,
                    element,
                    block,
                    heading_prefix=heading_prefix,
                    heading_ids=heading_ids,
                    chunk_size=chunk_size,
                    overlap=overlap,
                    start_index=start_index + len(chunks),
                )
            )
            continue

        candidate = _render_candidate(heading_prefix, [*buffer, element])
        if buffer and len(candidate) > chunk_size:
            flush()
        buffer.append(element)

    flush()
    return chunks


def _split_large_element(
    section: _Section,
    element: DocumentElement,
    block: str,
    *,
    heading_prefix: str,
    heading_ids: tuple[str, ...],
    chunk_size: int,
    overlap: int,
    start_index: int,
) -> list[StructuredChunk]:
    prefix_budget = len(heading_prefix) + 2 if heading_prefix else 0
    body_size = max(200, chunk_size - prefix_budget)
    body_overlap = min(overlap, max(body_size - 1, 0))
    pieces = chunk_text(block, chunk_size=body_size, overlap=body_overlap)
    chunks: list[StructuredChunk] = []
    for piece in pieces:
        text = f"{heading_prefix}\n\n{piece.text}".strip() if heading_prefix else piece.text
        chunks.append(
            StructuredChunk(
                index=start_index + len(chunks),
                text=text,
                provenance=_provenance(
                    section,
                    [element],
                    heading_ids=heading_ids,
                    split_element=True,
                ),
            )
        )
    return chunks


def _make_chunk(
    section: _Section,
    elements: list[DocumentElement],
    *,
    index: int,
    heading_prefix: str,
    heading_ids: tuple[str, ...],
    split_element: bool,
) -> StructuredChunk:
    return StructuredChunk(
        index=index,
        text=_render_candidate(heading_prefix, elements),
        provenance=_provenance(
            section,
            elements,
            heading_ids=heading_ids,
            split_element=split_element,
        ),
    )


def _render_candidate(heading_prefix: str, elements: list[DocumentElement]) -> str:
    body = "\n\n".join(
        block for block in (DocumentIR.render_element(element) for element in elements) if block
    ).strip()
    if heading_prefix and body:
        return f"{heading_prefix}\n\n{body}".strip()
    return heading_prefix or body


def _heading_prefix(headings: tuple[DocumentElement, ...]) -> str:
    rendered = [DocumentIR.render_element(element) for element in headings]
    return "\n".join(block for block in rendered if block).strip()


def _provenance(
    section: _Section,
    elements: list[DocumentElement],
    *,
    heading_ids: tuple[str, ...],
    split_element: bool,
) -> ChunkProvenance:
    pages = sorted(
        {element.location.page for element in elements if element.location.page is not None}
    )
    sheets = sorted(
        {element.location.sheet for element in elements if element.location.sheet is not None}
    )
    cell_ranges = [
        element.location.cell_range
        for element in elements
        if element.location.cell_range is not None
    ]
    start_lines = [
        element.location.start_line
        for element in elements
        if element.location.start_line is not None
    ]
    end_lines = [
        element.location.end_line for element in elements if element.location.end_line is not None
    ]
    return ChunkProvenance(
        element_ids=tuple(element.id for element in elements),
        element_orders=tuple(element.order for element in elements),
        element_kinds=tuple(element.kind.value for element in elements),
        pages=tuple(pages),
        sheets=tuple(sheets),
        cell_ranges=tuple(dict.fromkeys(cell_ranges)),
        start_line=min(start_lines) if start_lines else None,
        end_line=max(end_lines) if end_lines else None,
        heading_path=section.heading_path,
        context_element_ids=heading_ids,
        parent_key=section.key,
        split_element=split_element,
    )


def _quality_metrics(
    document: DocumentIR,
    chunks: list[StructuredChunk],
    chunk_size: int,
) -> ChunkQualityMetrics:
    if not chunks:
        return ChunkQualityMetrics(
            chunk_count=0,
            average_chars=0.0,
            min_chars=0,
            max_chars=0,
            oversized_rate=0.0,
            undersized_rate=0.0,
            duplicate_chunk_ratio=0.0,
            source_element_coverage=0.0,
            heading_context_coverage=0.0,
            split_element_count=0,
            atomic_split_count=0,
            heuristic_score=0,
            warnings=("No chunks were generated.",),
        )

    lengths = [chunk.char_count for chunk in chunks]
    oversized = sum(length > int(chunk_size * 1.15) for length in lengths)
    undersized_threshold = max(80, int(chunk_size * 0.2))
    parent_chunk_counts = Counter(chunk.provenance.parent_key for chunk in chunks)
    undersized = sum(
        chunk.char_count < undersized_threshold
        and parent_chunk_counts[chunk.provenance.parent_key] > 1
        for chunk in chunks
    )
    hashes = [chunk.content_hash for chunk in chunks]
    duplicate_count = sum(count - 1 for count in Counter(hashes).values() if count > 1)

    source_ids = {
        element.id
        for element in document.elements
        if element.kind != ElementKind.HEADING and DocumentIR.render_element(element)
    }
    covered_ids = {
        element_id
        for chunk in chunks
        for element_id in chunk.provenance.element_ids
        if element_id in source_ids
    }
    source_coverage = len(covered_ids) / len(source_ids) if source_ids else 1.0

    contextual_chunks = [chunk for chunk in chunks if chunk.provenance.heading_path]
    heading_coverage = (
        sum(bool(chunk.provenance.context_element_ids) for chunk in contextual_chunks)
        / len(contextual_chunks)
        if contextual_chunks
        else 1.0
    )

    split_chunks = [chunk for chunk in chunks if chunk.provenance.split_element]
    atomic_split_count = sum(
        any(ElementKind(kind) in _ATOMIC_KINDS for kind in chunk.provenance.element_kinds)
        for chunk in split_chunks
    )

    oversized_rate = oversized / len(chunks)
    undersized_rate = undersized / len(chunks)
    duplicate_ratio = duplicate_count / len(chunks)

    penalty = (
        oversized_rate * 20
        + undersized_rate * 10
        + (1.0 - source_coverage) * 30
        + (1.0 - heading_coverage) * 15
        + duplicate_ratio * 20
        + min(atomic_split_count * 5, 20)
    )
    heuristic_score = max(0, min(100, round(100 - penalty)))

    warnings: list[str] = []
    if oversized:
        warnings.append(f"{oversized} chunk(s) exceed 115% of the target size.")
    if undersized:
        warnings.append(
            f"{undersized} split-section fragment(s) are smaller than 20% of the target size."
        )
    if duplicate_count:
        warnings.append(f"{duplicate_count} duplicate chunk(s) were detected.")
    if source_coverage < 1.0:
        warnings.append("Some searchable source elements are not covered by chunk provenance.")
    if atomic_split_count:
        warnings.append(
            f"{atomic_split_count} atomic element chunk(s) required fallback splitting."
        )

    return ChunkQualityMetrics(
        chunk_count=len(chunks),
        average_chars=round(mean(lengths), 2),
        min_chars=min(lengths),
        max_chars=max(lengths),
        oversized_rate=round(oversized_rate, 4),
        undersized_rate=round(undersized_rate, 4),
        duplicate_chunk_ratio=round(duplicate_ratio, 4),
        source_element_coverage=round(source_coverage, 4),
        heading_context_coverage=round(heading_coverage, 4),
        split_element_count=len(split_chunks),
        atomic_split_count=atomic_split_count,
        heuristic_score=heuristic_score,
        warnings=tuple(warnings),
    )
