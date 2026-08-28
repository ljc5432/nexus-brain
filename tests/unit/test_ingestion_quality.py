from nexus_core.knowledge.document_ir import (
    DocumentElement,
    DocumentIR,
    ElementKind,
    FormulaPayload,
    ImagePayload,
    SourceLocation,
    TablePayload,
)
from nexus_core.knowledge.quality import (
    QUALITY_REPORT_SCHEMA_VERSION,
    evaluate_ingestion_quality,
    evaluate_ingestion_quality_from_payload,
)
from nexus_core.knowledge.structured_chunker import build_chunk_plan


def _mixed_document() -> DocumentIR:
    return DocumentIR(
        parser_id="quality-test",
        source_filename="mixed.pdf",
        media_type="application/pdf",
        metadata={"ocr_enabled": False, "ocr_strategy": "fallback"},
        elements=[
            DocumentElement(
                id="h1",
                kind=ElementKind.HEADING,
                order=0,
                text="Results",
                level=1,
                location=SourceLocation(page=1),
            ),
            DocumentElement(
                id="p1",
                kind=ElementKind.PARAGRAPH,
                order=1,
                text="The evaluation compares the proposed model against two baselines.",
                location=SourceLocation(page=1),
            ),
            DocumentElement(
                id="t1",
                kind=ElementKind.TABLE,
                order=2,
                location=SourceLocation(page=1),
                table=TablePayload(
                    caption="Benchmark",
                    headers=["Model", "F1"],
                    rows=[["A", "0.80"], ["B", "0.84"]],
                ),
            ),
            DocumentElement(
                id="f1",
                kind=ElementKind.FORMULA,
                order=3,
                location=SourceLocation(page=2),
                formula=FormulaPayload(source_text="F1 = 2PR / (P + R)"),
            ),
            DocumentElement(
                id="i1",
                kind=ElementKind.IMAGE,
                order=4,
                location=SourceLocation(page=2),
                image=ImagePayload(asset_ref="docling:#/pictures/1", caption="Architecture"),
            ),
        ],
    )


def test_quality_report_is_deterministic_for_structurally_complete_document() -> None:
    document = _mixed_document()
    plan = build_chunk_plan(document, chunk_size=1000, overlap=50)

    report = evaluate_ingestion_quality(document, plan, parsing_ms=25, chunking_ms=3)

    assert report.schema_version == QUALITY_REPORT_SCHEMA_VERSION
    assert report.status == "pass"
    assert report.parsing.page_count == 2
    assert report.parsing.reading_order_consistent is True
    assert report.coverage.text_coverage == 1.0
    assert report.coverage.table_coverage == 1.0
    assert report.coverage.formula_coverage == 1.0
    assert report.coverage.image_coverage == 1.0
    assert report.chunking.source_element_coverage == 1.0
    assert report.warnings == []


def test_quality_report_flags_atomic_fallback_splits() -> None:
    document = DocumentIR(
        parser_id="quality-test",
        source_filename="table.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        elements=[
            DocumentElement(
                id="t1",
                kind=ElementKind.TABLE,
                order=0,
                table=TablePayload(
                    headers=["Name", "Value", "Notes"],
                    rows=[[f"row-{index}", str(index), "long note " * 20] for index in range(16)],
                ),
            )
        ],
    )
    plan = build_chunk_plan(document, chunk_size=260, overlap=30)

    report = evaluate_ingestion_quality(document, plan)

    assert report.status == "warning"
    assert report.chunking.atomic_split_count > 0
    assert any(item.code == "CHUNK_ATOMIC_ELEMENT_SPLIT" for item in report.warnings)


def test_quality_report_can_be_rebuilt_from_persisted_chunk_plan() -> None:
    document = _mixed_document()
    plan = build_chunk_plan(document, chunk_size=1000, overlap=50)

    report = evaluate_ingestion_quality_from_payload(document, plan.as_dict())

    assert report.parsing.parser_id == "quality-test"
    assert report.chunking.strategy_id == "structure-aware-v2"
    assert report.chunking.chunk_count == len(plan.chunks)
    assert report.chunking.source_element_coverage == 1.0


def test_quality_rebuild_corrects_legacy_undersized_false_positive() -> None:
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
    payload = plan.as_dict()
    quality = payload["quality"]
    assert isinstance(quality, dict)
    quality["undersized_rate"] = 1.0
    quality["heuristic_score"] = 90

    report = evaluate_ingestion_quality_from_payload(document, payload)

    assert report.schema_version == QUALITY_REPORT_SCHEMA_VERSION
    assert report.chunking.undersized_rate == 0.0
    assert report.chunking.heuristic_score == 100
    assert all(item.code != "CHUNK_UNDERSIZED" for item in report.warnings)
