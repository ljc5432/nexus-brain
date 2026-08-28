from __future__ import annotations

import pytest
from nexus_core.knowledge.document_ir import (
    DOCUMENT_IR_SCHEMA_VERSION,
    DocumentElement,
    DocumentIR,
    ElementKind,
    FormulaPayload,
    ImagePayload,
    SourceLocation,
    TablePayload,
)
from pydantic import ValidationError


def test_document_ir_keeps_ordered_semantic_elements_and_renders_search_text() -> None:
    document = DocumentIR(
        parser_id="test-parser",
        source_filename="paper.pdf",
        media_type="application/pdf",
        title="Attention",
        elements=[
            DocumentElement(
                id="heading-1",
                kind=ElementKind.HEADING,
                order=0,
                text="Attention",
                level=2,
                location=SourceLocation(page=1),
            ),
            DocumentElement(
                id="paragraph-1",
                kind=ElementKind.PARAGRAPH,
                order=1,
                text="Queries are compared with keys.",
                location=SourceLocation(page=1),
            ),
            DocumentElement(
                id="formula-1",
                kind=ElementKind.FORMULA,
                order=2,
                formula=FormulaPayload(latex="softmax(QK^T)V"),
                location=SourceLocation(page=1),
            ),
            DocumentElement(
                id="table-1",
                kind=ElementKind.TABLE,
                order=3,
                table=TablePayload(
                    caption="Results",
                    headers=["Model", "Score"],
                    rows=[["A", "90"], ["B", "92"]],
                ),
                location=SourceLocation(page=2),
            ),
            DocumentElement(
                id="image-1",
                kind=ElementKind.IMAGE,
                order=4,
                image=ImagePayload(caption="Architecture", description="Transformer diagram"),
                location=SourceLocation(page=2),
            ),
        ],
    )

    assert document.schema_version == DOCUMENT_IR_SCHEMA_VERSION
    assert document.element_counts() == {
        "formula": 1,
        "heading": 1,
        "image": 1,
        "paragraph": 1,
        "table": 1,
    }
    text = document.to_search_text()
    assert "## Attention" in text
    assert "softmax(QK^T)V" in text
    assert "Model | Score" in text
    assert "B | 92" in text
    assert "Transformer diagram" in text


def test_document_ir_rejects_duplicate_ids_and_non_monotonic_order() -> None:
    first = DocumentElement(
        id="same",
        kind=ElementKind.PARAGRAPH,
        order=0,
        text="one",
    )
    duplicate = DocumentElement(
        id="same",
        kind=ElementKind.PARAGRAPH,
        order=1,
        text="two",
    )
    with pytest.raises(ValidationError, match="element ids must be unique"):
        DocumentIR(
            parser_id="test",
            source_filename="a.txt",
            media_type="text/plain",
            elements=[first, duplicate],
        )

    out_of_order = DocumentElement(
        id="other",
        kind=ElementKind.PARAGRAPH,
        order=3,
        text="three",
    )
    with pytest.raises(ValidationError, match="element order must be unique and ascending"):
        DocumentIR(
            parser_id="test",
            source_filename="a.txt",
            media_type="text/plain",
            elements=[out_of_order, first],
        )


def test_document_element_validates_semantic_payload() -> None:
    with pytest.raises(ValidationError, match="heading elements require a level"):
        DocumentElement(
            id="h",
            kind=ElementKind.HEADING,
            order=0,
            text="Heading",
        )

    with pytest.raises(ValidationError, match="table elements require a table payload"):
        DocumentElement(
            id="t",
            kind=ElementKind.TABLE,
            order=0,
        )
