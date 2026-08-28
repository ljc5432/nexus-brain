from __future__ import annotations

from collections import Counter
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

DOCUMENT_IR_SCHEMA_VERSION = "nexus-document-ir/v1"


class ElementKind(StrEnum):
    """Stable semantic element kinds shared by every document parser."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    CODE = "code"
    TABLE = "table"
    FORMULA = "formula"
    IMAGE = "image"
    CHART = "chart"


class BoundingBox(BaseModel):
    """Layout coordinates copied from a parser without normalizing coordinate origin."""

    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str | None = None

    @model_validator(mode="after")
    def validate_horizontal_range(self) -> Self:
        if self.right < self.left:
            raise ValueError("bounding-box right cannot be smaller than left")
        return self


class SourceLocation(BaseModel):
    """Parser-neutral provenance for pages, text lines, spreadsheets and layout regions."""

    page: int | None = Field(default=None, ge=1)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    sheet: str | None = Field(default=None, max_length=160)
    cell_range: str | None = Field(default=None, max_length=80)
    bbox: BoundingBox | None = None

    @model_validator(mode="after")
    def validate_line_range(self) -> Self:
        if (
            self.start_line is not None
            and self.end_line is not None
            and self.end_line < self.start_line
        ):
            raise ValueError("end_line cannot be before start_line")
        return self


class TablePayload(BaseModel):
    caption: str | None = None
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class FormulaPayload(BaseModel):
    latex: str | None = None
    mathml: str | None = None
    omml: str | None = None
    source_text: str | None = None


class ImagePayload(BaseModel):
    asset_ref: str | None = None
    caption: str | None = None
    description: str | None = None


class DocumentElement(BaseModel):
    """One ordered semantic unit in the Nexus document intermediate representation."""

    id: str = Field(min_length=1, max_length=120)
    kind: ElementKind
    order: int = Field(ge=0)
    text: str | None = None
    level: int | None = Field(default=None, ge=1, le=6)
    location: SourceLocation = Field(default_factory=SourceLocation)
    table: TablePayload | None = None
    formula: FormulaPayload | None = None
    image: ImagePayload | None = None
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_kind_payload(self) -> Self:
        if self.kind == ElementKind.HEADING and self.level is None:
            raise ValueError("heading elements require a level")
        if self.kind != ElementKind.HEADING and self.level is not None:
            raise ValueError("only heading elements may define a level")
        if self.kind == ElementKind.TABLE and self.table is None:
            raise ValueError("table elements require a table payload")
        if self.kind == ElementKind.FORMULA and self.formula is None:
            raise ValueError("formula elements require a formula payload")
        if self.kind in {ElementKind.IMAGE, ElementKind.CHART} and self.image is None:
            raise ValueError("image/chart elements require an image payload")
        if (
            self.kind
            in {
                ElementKind.HEADING,
                ElementKind.PARAGRAPH,
                ElementKind.LIST_ITEM,
                ElementKind.CODE,
            }
            and not (self.text or "").strip()
        ):
            raise ValueError(f"{self.kind.value} elements require non-empty text")
        return self


class DocumentIR(BaseModel):
    """Parser-neutral representation consumed by chunking, inspection and retrieval stages."""

    schema_version: str = DOCUMENT_IR_SCHEMA_VERSION
    parser_id: str = Field(min_length=1, max_length=120)
    source_filename: str = Field(min_length=1, max_length=260)
    media_type: str = Field(min_length=1, max_length=120)
    title: str | None = Field(default=None, max_length=240)
    elements: list[DocumentElement]
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_elements(self) -> Self:
        if not self.elements:
            raise ValueError("document IR must contain at least one element")
        ids = [element.id for element in self.elements]
        if len(ids) != len(set(ids)):
            raise ValueError("document element ids must be unique")
        orders = [element.order for element in self.elements]
        if orders != sorted(orders) or len(orders) != len(set(orders)):
            raise ValueError("document element order must be unique and ascending")
        return self

    def element_counts(self) -> dict[str, int]:
        counts = Counter(element.kind.value for element in self.elements)
        return dict(sorted(counts.items()))

    def to_search_text(self) -> str:
        rendered: list[str] = []
        for element in self.elements:
            block = self.render_element(element)
            if block:
                rendered.append(block)
        return "\n\n".join(rendered).strip()

    @staticmethod
    def render_element(element: DocumentElement) -> str:
        if element.kind == ElementKind.HEADING:
            assert element.level is not None
            assert element.text is not None
            return f"{'#' * element.level} {element.text.strip()}"
        if element.kind == ElementKind.LIST_ITEM:
            assert element.text is not None
            return f"- {element.text.strip()}"
        if element.kind == ElementKind.CODE:
            assert element.text is not None
            language = str(element.metadata.get("language") or "").strip()
            return f"```{language}\n{element.text.rstrip()}\n```"
        if element.kind == ElementKind.TABLE:
            assert element.table is not None
            rows: list[str] = []
            if element.table.caption:
                rows.append(element.table.caption.strip())
            if element.table.headers:
                rows.append(" | ".join(element.table.headers))
            rows.extend(" | ".join(row) for row in element.table.rows)
            return "\n".join(row for row in rows if row.strip())
        if element.kind == ElementKind.FORMULA:
            assert element.formula is not None
            return (
                element.formula.latex
                or element.formula.source_text
                or element.formula.mathml
                or element.formula.omml
                or ""
            ).strip()
        if element.kind in {ElementKind.IMAGE, ElementKind.CHART}:
            assert element.image is not None
            return (element.image.description or element.image.caption or "").strip()
        return (element.text or "").strip()
