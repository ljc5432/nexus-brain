from __future__ import annotations

from nexus_core.knowledge.document_ir import (
    DocumentElement,
    DocumentIR,
    ElementKind,
    SourceLocation,
    TablePayload,
)
from nexus_core.knowledge.structured_chunker import (
    CHUNK_PLAN_SCHEMA_VERSION,
    STRUCTURE_AWARE_CHUNKER_ID,
    build_chunk_plan,
)


def _markdown_like_ir() -> DocumentIR:
    return DocumentIR(
        parser_id="test-structural",
        source_filename="paper.md",
        media_type="text/markdown",
        title="Transformer",
        elements=[
            DocumentElement(
                id="h1",
                kind=ElementKind.HEADING,
                order=0,
                text="Transformer",
                level=1,
                location=SourceLocation(start_line=1, end_line=1),
            ),
            DocumentElement(
                id="p1",
                kind=ElementKind.PARAGRAPH,
                order=1,
                text="Architecture overview. " * 8,
                location=SourceLocation(start_line=3, end_line=4),
            ),
            DocumentElement(
                id="h2",
                kind=ElementKind.HEADING,
                order=2,
                text="Attention",
                level=2,
                location=SourceLocation(start_line=6, end_line=6),
            ),
            DocumentElement(
                id="p2",
                kind=ElementKind.PARAGRAPH,
                order=3,
                text="Queries compare with keys before values are aggregated. " * 7,
                location=SourceLocation(start_line=8, end_line=9),
            ),
            DocumentElement(
                id="p3",
                kind=ElementKind.PARAGRAPH,
                order=4,
                text="Scaled dot product attention keeps related context together. " * 6,
                location=SourceLocation(start_line=11, end_line=12),
            ),
        ],
    )


def test_structure_aware_chunker_repeats_heading_context_and_tracks_provenance() -> None:
    plan = build_chunk_plan(_markdown_like_ir(), chunk_size=300, overlap=40)

    assert plan.schema_version == CHUNK_PLAN_SCHEMA_VERSION
    assert plan.strategy_id == STRUCTURE_AWARE_CHUNKER_ID
    assert len(plan.parents) == 2
    assert len(plan.chunks) >= 3

    attention_chunks = [
        chunk for chunk in plan.chunks if chunk.provenance.parent_key == "section:h2"
    ]
    assert len(attention_chunks) >= 2
    assert all("# Transformer" in chunk.text for chunk in attention_chunks)
    assert all("## Attention" in chunk.text for chunk in attention_chunks)
    assert all(
        chunk.provenance.heading_path == ("Transformer", "Attention") for chunk in attention_chunks
    )
    assert all(chunk.provenance.context_element_ids == ("h1", "h2") for chunk in attention_chunks)
    assert {"p2", "p3"}.issubset(
        {element_id for chunk in attention_chunks for element_id in chunk.provenance.element_ids}
    )
    assert plan.quality.source_element_coverage == 1.0
    assert plan.quality.heading_context_coverage == 1.0


def test_chunk_plan_is_deterministic_and_contains_parent_child_foundation() -> None:
    document = _markdown_like_ir()
    first = build_chunk_plan(document, chunk_size=320, overlap=30)
    second = build_chunk_plan(document, chunk_size=320, overlap=30)

    assert first.as_dict() == second.as_dict()
    assert {parent.key for parent in first.parents} == {"section:h1", "section:h2"}
    assert all(chunk.provenance.parent_key for chunk in first.chunks)
    assert all(chunk.provenance.element_orders for chunk in first.chunks)
    assert [chunk.index for chunk in first.chunks] == list(range(len(first.chunks)))


def test_large_atomic_element_uses_fallback_and_quality_warning() -> None:
    document = DocumentIR(
        parser_id="table-test",
        source_filename="table.pdf",
        media_type="application/pdf",
        elements=[
            DocumentElement(
                id="h1",
                kind=ElementKind.HEADING,
                order=0,
                text="Results",
                level=1,
            ),
            DocumentElement(
                id="t1",
                kind=ElementKind.TABLE,
                order=1,
                table=TablePayload(
                    caption="Large benchmark",
                    headers=["Model", "Score", "Notes"],
                    rows=[
                        [f"Model {index}", str(index), "long notes " * 12] for index in range(12)
                    ],
                ),
            ),
        ],
    )

    plan = build_chunk_plan(document, chunk_size=260, overlap=30)

    assert len(plan.chunks) > 1
    assert all(chunk.provenance.split_element for chunk in plan.chunks)
    assert plan.quality.split_element_count == len(plan.chunks)
    assert plan.quality.atomic_split_count == len(plan.chunks)
    assert any("atomic element" in warning for warning in plan.quality.warnings)


def test_single_small_document_is_not_penalized_as_undersized() -> None:
    document = DocumentIR(
        parser_id="plain",
        source_filename="note.txt",
        media_type="text/plain",
        elements=[
            DocumentElement(
                id="p1",
                kind=ElementKind.PARAGRAPH,
                order=0,
                text="Small but complete note.",
            )
        ],
    )

    plan = build_chunk_plan(document, chunk_size=500, overlap=50)

    assert len(plan.chunks) == 1
    assert plan.quality.undersized_rate == 0.0
    assert plan.quality.source_element_coverage == 1.0
    assert plan.quality.heuristic_score == 100


def test_short_complete_sections_are_not_penalized_as_undersized() -> None:
    document = DocumentIR(
        parser_id="markdown",
        source_filename="short-sections.md",
        media_type="text/markdown",
        elements=[
            DocumentElement(
                id="h1",
                kind=ElementKind.HEADING,
                order=0,
                text="One",
                level=1,
            ),
            DocumentElement(
                id="p1",
                kind=ElementKind.PARAGRAPH,
                order=1,
                text="Complete short section one.",
            ),
            DocumentElement(
                id="h2",
                kind=ElementKind.HEADING,
                order=2,
                text="Two",
                level=1,
            ),
            DocumentElement(
                id="p2",
                kind=ElementKind.PARAGRAPH,
                order=3,
                text="Complete short section two.",
            ),
        ],
    )

    plan = build_chunk_plan(document, chunk_size=500, overlap=50)

    assert len(plan.chunks) == 2
    assert plan.quality.undersized_rate == 0.0
    assert plan.quality.heuristic_score == 100


def test_small_tail_after_section_split_is_still_penalized() -> None:
    document = DocumentIR(
        parser_id="markdown",
        source_filename="split-tail.md",
        media_type="text/markdown",
        elements=[
            DocumentElement(
                id="h1",
                kind=ElementKind.HEADING,
                order=0,
                text="Section",
                level=1,
            ),
            DocumentElement(
                id="p1",
                kind=ElementKind.PARAGRAPH,
                order=1,
                text="A" * 285,
            ),
            DocumentElement(
                id="p2",
                kind=ElementKind.PARAGRAPH,
                order=2,
                text="tiny tail",
            ),
        ],
    )

    plan = build_chunk_plan(document, chunk_size=300, overlap=30)

    assert len(plan.chunks) == 2
    assert plan.quality.undersized_rate == 0.5
    assert any("split-section fragment" in warning for warning in plan.quality.warnings)
