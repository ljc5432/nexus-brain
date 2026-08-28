from __future__ import annotations

import pytest
from nexus_core.knowledge.document_ir import DocumentElement, DocumentIR, ElementKind
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parser import parse_document, parse_document_ir
from nexus_core.knowledge.parsers.base import DocumentParser, ParserInput
from nexus_core.knowledge.parsers.registry import ParserRegistry, build_default_parser_registry


class FakeParser(DocumentParser):
    parser_id = "one"
    supported_suffixes = frozenset({".txt"})

    def parse(self, source: ParserInput) -> DocumentIR:
        return DocumentIR(
            parser_id=self.parser_id,
            source_filename=source.filename,
            media_type=source.media_type,
            elements=[
                DocumentElement(
                    id="e000000",
                    kind=ElementKind.PARAGRAPH,
                    order=0,
                    text="fake",
                )
            ],
        )


class SecondFakeParser(FakeParser):
    parser_id = "two"
    supported_suffixes = frozenset({"txt"})


def test_parser_registry_rejects_ambiguous_suffix_ownership() -> None:
    registry = ParserRegistry([FakeParser()])

    with pytest.raises(ValueError, match="already owned"):
        registry.register(SecondFakeParser())


def test_default_registry_exposes_document_intelligence_formats_behind_adapters() -> None:
    registry = build_default_parser_registry()

    assert registry.supported_suffixes == (
        ".docx",
        ".markdown",
        ".md",
        ".pdf",
        ".txt",
        ".xlsx",
    )
    assert (
        registry.resolve(ParserInput("notes.txt", "text/plain", b"hello")).parser_id
        == "plain-text-v1"
    )
    assert (
        registry.resolve(ParserInput("notes.md", "text/markdown", b"# Hi")).parser_id
        == "markdown-structural-v1"
    )
    assert (
        registry.resolve(ParserInput("paper.pdf", "application/pdf", b"%PDF-")).parser_id
        == "docling-advanced-v1"
    )
    assert (
        registry.resolve(ParserInput("report.docx", "application/octet-stream", b"zip")).parser_id
        == "docling-advanced-v1"
    )
    assert (
        registry.resolve(ParserInput("data.xlsx", "application/octet-stream", b"zip")).parser_id
        == "xlsx-openpyxl-structural-v1"
    )


def test_plain_text_parser_builds_paragraph_ir_with_line_provenance() -> None:
    document = parse_document_ir(
        "notes.txt",
        b"First line\ncontinues here\n\nSecond paragraph\n",
        media_type="text/plain",
    )

    assert document.parser_id == "plain-text-v1"
    assert [element.kind for element in document.elements] == [
        ElementKind.PARAGRAPH,
        ElementKind.PARAGRAPH,
    ]
    assert document.elements[0].text == "First line continues here"
    assert document.elements[0].location.start_line == 1
    assert document.elements[0].location.end_line == 2
    assert document.elements[1].location.start_line == 4


def test_markdown_parser_preserves_heading_list_and_code_structure() -> None:
    content = (
        b"# Project\n\nIntro paragraph.\n\n- First\n2. Second\n\n```python\nprint('ok')\n```\n"
    )
    document = parse_document_ir("README.md", content, media_type="text/markdown")

    assert document.title == "Project"
    assert [element.kind for element in document.elements] == [
        ElementKind.HEADING,
        ElementKind.PARAGRAPH,
        ElementKind.LIST_ITEM,
        ElementKind.LIST_ITEM,
        ElementKind.CODE,
    ]
    assert document.elements[0].level == 1
    assert document.elements[-1].metadata["language"] == "python"
    assert "```python" in document.to_search_text()


def test_legacy_text_facade_is_now_backed_by_document_ir() -> None:
    text = parse_document("notes.md", b"# Title\n\n- item\n")

    assert text == "# Title\n\n- item"


def test_unregistered_document_type_has_stable_error() -> None:
    with pytest.raises(IngestionError) as captured:
        parse_document_ir("notes.ppt", b"not-yet-supported")

    assert captured.value.code == "DOCUMENT_TYPE_UNSUPPORTED"
