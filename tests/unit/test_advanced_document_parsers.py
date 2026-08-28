from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from typing import Any, ClassVar

import pytest
from nexus_core.knowledge.document_ir import ElementKind
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parsers.base import ParserInput
from nexus_core.knowledge.parsers.docling import DoclingDocumentParser
from nexus_core.knowledge.parsers.xlsx import XlsxParser
from nexus_core.knowledge.structured_chunker import build_chunk_plan
from openpyxl import Workbook


@dataclass
class FakeBBox:
    left: float = 10.0
    top: float = 20.0
    right: float = 120.0
    bottom: float = 80.0
    coord_origin: str = "TOPLEFT"

    def __getattr__(self, name: str) -> float:
        aliases = {
            "l": self.left,
            "t": self.top,
            "r": self.right,
            "b": self.bottom,
        }
        try:
            return aliases[name]
        except KeyError as error:
            raise AttributeError(name) from error


@dataclass
class FakeProv:
    page_no: int = 2
    bbox: FakeBBox = field(default_factory=FakeBBox)


class FakeTextItem:
    def __init__(self, label: str, text: str, *, level: int | None = None) -> None:
        self.label = label
        self.text = text
        self.orig = text
        self.level = level
        self.prov = [FakeProv()]
        self.self_ref = f"#/texts/{label}"


class FakeFrame:
    columns: ClassVar[tuple[str, str]] = ("Model", "Score")

    def itertuples(self, *, index: bool, name: None):
        return iter([("A", 90), ("B", 92)])


class FakeTable:
    label = "table"
    self_ref = "#/tables/0"

    def __init__(self) -> None:
        self.prov = [FakeProv()]

    def export_to_dataframe(self, *, doc: Any) -> FakeFrame:
        return FakeFrame()

    def caption_text(self, doc: Any) -> str:
        return "Benchmark results"


class FakePicture:
    label = "picture"
    self_ref = "#/pictures/0"

    def __init__(self) -> None:
        self.prov = [FakeProv()]
        self.annotations: list[Any] = []

    def caption_text(self, doc: Any) -> str:
        return "Transformer architecture"


class FakeDocument:
    def iterate_items(self, *, traverse_pictures: bool):
        yield FakeTextItem("title", "Research Paper", level=1), 1
        yield FakeTextItem("section_header", "Results", level=2), 2
        yield FakeTextItem("text", "The experiment improves accuracy."), 2
        yield FakeTextItem("formula", "E = mc^2"), 2
        yield FakeTable(), 2
        yield FakePicture(), 2


class FakeRuntime:
    def __init__(self) -> None:
        self.ocr_calls: list[bool] = []

    def convert(self, source: ParserInput, *, enable_ocr: bool) -> FakeDocument:
        self.ocr_calls.append(enable_ocr)
        return FakeDocument()


def test_docling_adapter_maps_layout_table_formula_and_picture_to_nexus_ir() -> None:
    runtime = FakeRuntime()
    parser = DoclingDocumentParser(runtime_factory=lambda: runtime)
    document = parser.parse(ParserInput("paper.pdf", "application/pdf", b"%PDF-fake"))

    assert document.parser_id == "docling-advanced-v1"
    assert runtime.ocr_calls == [False]
    assert document.metadata["ocr_enabled"] is False
    assert [element.kind for element in document.elements] == [
        ElementKind.HEADING,
        ElementKind.HEADING,
        ElementKind.PARAGRAPH,
        ElementKind.FORMULA,
        ElementKind.TABLE,
        ElementKind.IMAGE,
    ]
    assert document.elements[0].location.page == 2
    assert document.elements[0].location.bbox is not None
    assert document.elements[3].formula is not None
    assert document.elements[3].formula.latex == "E = mc^2"
    assert document.elements[4].table is not None
    assert document.elements[4].table.headers == ["Model", "Score"]
    assert document.elements[5].image is not None
    assert document.elements[5].image.caption == "Transformer architecture"


def test_pdf_uses_ocr_only_when_text_first_pass_has_no_searchable_content() -> None:
    class EmptyDocument:
        def iterate_items(self, *, traverse_pictures: bool):
            yield FakePicture(), 1

    class OcrFallbackRuntime:
        def __init__(self) -> None:
            self.calls: list[bool] = []

        def convert(self, source: ParserInput, *, enable_ocr: bool) -> Any:
            self.calls.append(enable_ocr)
            return FakeDocument() if enable_ocr else EmptyDocument()

    runtime = OcrFallbackRuntime()
    parser = DoclingDocumentParser(runtime_factory=lambda: runtime)
    document = parser.parse(ParserInput("scan.pdf", "application/pdf", b"%PDF-fake"))

    assert runtime.calls == [False, True]
    assert document.metadata["ocr_enabled"] is True


def test_docling_download_failures_have_actionable_error_code() -> None:
    class DownloadFileException(Exception):
        pass

    class FailingRuntime:
        def convert(self, source: ParserInput, *, enable_ocr: bool) -> Any:
            raise DownloadFileException("Failed to download OCR model")

    parser = DoclingDocumentParser(runtime_factory=FailingRuntime)
    with pytest.raises(IngestionError) as exc_info:
        parser.parse(ParserInput("scan.pdf", "application/pdf", b"%PDF-fake"))

    assert exc_info.value.code == "DOCUMENT_MODEL_DOWNLOAD_FAILED"
    assert "Prefetch" in exc_info.value.message


def test_docx_omml_is_preserved_when_vendor_document_has_no_formula_item() -> None:
    document_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
      xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
      <w:body><w:p><m:oMath><m:r><m:t>x</m:t></m:r><m:r><m:t>+1</m:t></m:r></m:oMath></w:p></w:body>
    </w:document>"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document_xml)

    class DocxRuntime:
        def convert(self, source: ParserInput, *, enable_ocr: bool) -> Any:
            assert enable_ocr is False

            class Doc:
                def iterate_items(self, *, traverse_pictures: bool):
                    yield FakeTextItem("text", "Equation below"), 1

            return Doc()

    parser = DoclingDocumentParser(runtime_factory=DocxRuntime)
    document = parser.parse(
        ParserInput(
            "math.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            buffer.getvalue(),
        )
    )

    formulas = [element for element in document.elements if element.kind == ElementKind.FORMULA]
    assert len(formulas) == 1
    assert formulas[0].formula is not None
    assert formulas[0].formula.source_text == "x+1"
    assert formulas[0].formula.omml is not None
    assert "oMath" in formulas[0].formula.omml


def test_xlsx_parser_preserves_sheet_table_formula_and_chunk_provenance() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet.append(["Product", "Revenue", "Growth"])
    sheet.append(["A", 120, 0.15])
    sheet.append(["B", 170, "=B3/B2-1"])
    buffer = io.BytesIO()
    workbook.save(buffer)

    parser = XlsxParser()
    document = parser.parse(
        ParserInput(
            "revenue.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            buffer.getvalue(),
        )
    )

    assert document.parser_id == "xlsx-openpyxl-structural-v1"
    assert document.metadata["formula_cells"] == 1
    assert document.elements[0].kind == ElementKind.HEADING
    table = next(element for element in document.elements if element.kind == ElementKind.TABLE)
    assert table.table is not None
    assert table.table.headers == ["Product", "Revenue", "Growth"]
    assert table.location.sheet == "Revenue"
    formula = next(element for element in document.elements if element.kind == ElementKind.FORMULA)
    assert formula.formula is not None
    assert formula.formula.source_text == "=B3/B2-1"
    assert formula.location.cell_range == "C3"

    plan = build_chunk_plan(document, chunk_size=500, overlap=50)
    spreadsheet_chunks = [chunk for chunk in plan.chunks if chunk.provenance.sheets]
    assert spreadsheet_chunks
    assert spreadsheet_chunks[0].provenance.sheets == ("Revenue",)
    assert any(chunk.provenance.cell_ranges for chunk in spreadsheet_chunks)
