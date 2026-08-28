from __future__ import annotations

import io
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from openpyxl import load_workbook  # type: ignore[import-untyped]
from openpyxl.utils import get_column_letter  # type: ignore[import-untyped]

from nexus_core.knowledge.document_ir import (
    DocumentElement,
    DocumentIR,
    ElementKind,
    FormulaPayload,
    ImagePayload,
    SourceLocation,
    TablePayload,
)
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parsers.base import DocumentParser, ParserInput

_MAX_SHEETS = 100
_MAX_USED_ROWS = 50_000
_MAX_USED_COLUMNS = 256
_MAX_CELLS = 250_000
_TABLE_ROWS_PER_ELEMENT = 100


class XlsxParser(DocumentParser):
    """Spreadsheet parser that preserves sheet/table structure and formulas deterministically."""

    parser_id = "xlsx-openpyxl-structural-v1"
    supported_suffixes = frozenset({".xlsx"})

    def parse(self, source: ParserInput) -> DocumentIR:
        try:
            formula_book = load_workbook(
                io.BytesIO(source.content),
                data_only=False,
                read_only=False,
            )
            value_book = load_workbook(
                io.BytesIO(source.content),
                data_only=True,
                read_only=True,
            )
        except Exception as error:
            raise IngestionError(
                code="DOCUMENT_PARSE_FAILED",
                message="The XLSX workbook could not be parsed.",
            ) from error

        if len(formula_book.worksheets) > _MAX_SHEETS:
            raise IngestionError(
                code="DOCUMENT_TOO_COMPLEX",
                message="The workbook contains too many sheets for local ingestion.",
            )

        elements: list[DocumentElement] = []
        formula_count = 0
        processed_sheets = 0
        for sheet in formula_book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            value_sheet = value_book[sheet.title]
            if not self._sheet_has_content(sheet):
                continue
            self._guard_sheet_size(sheet)
            processed_sheets += 1
            elements.append(
                DocumentElement(
                    id=_element_id(len(elements)),
                    kind=ElementKind.HEADING,
                    order=len(elements),
                    text=f"Sheet: {sheet.title}",
                    level=1,
                    location=SourceLocation(sheet=sheet.title),
                    metadata={"sheet": sheet.title},
                )
            )

            matrix = _sheet_matrix(sheet)
            if matrix:
                header_row_number, headers, data_rows = matrix
                offsets = range(0, len(data_rows), _TABLE_ROWS_PER_ELEMENT) if data_rows else (0,)
                for offset in offsets:
                    row_slice = data_rows[offset : offset + _TABLE_ROWS_PER_ELEMENT]
                    first_row = header_row_number + 1 + offset
                    last_row = first_row + len(row_slice) - 1 if row_slice else header_row_number
                    last_column = max(len(headers), max((len(row) for row in row_slice), default=1))
                    cell_range = (
                        f"A{header_row_number}:{get_column_letter(last_column)}"
                        f"{max(last_row, header_row_number)}"
                    )
                    elements.append(
                        DocumentElement(
                            id=_element_id(len(elements)),
                            kind=ElementKind.TABLE,
                            order=len(elements),
                            table=TablePayload(
                                caption=f"Sheet {sheet.title} · {cell_range}",
                                headers=headers,
                                rows=row_slice,
                            ),
                            location=SourceLocation(
                                sheet=sheet.title,
                                cell_range=cell_range,
                            ),
                            metadata={
                                "sheet": sheet.title,
                                "header_row": header_row_number,
                                "data_row_start": first_row,
                                "data_row_end": last_row,
                            },
                        )
                    )

            for row in sheet.iter_rows(
                min_row=1,
                max_row=min(sheet.max_row, _MAX_USED_ROWS),
                min_col=1,
                max_col=min(sheet.max_column, _MAX_USED_COLUMNS),
            ):
                for cell in row:
                    value = cell.value
                    if not _is_formula(cell, value):
                        continue
                    formula_count += 1
                    cached = value_sheet[cell.coordinate].value
                    elements.append(
                        DocumentElement(
                            id=_element_id(len(elements)),
                            kind=ElementKind.FORMULA,
                            order=len(elements),
                            formula=FormulaPayload(source_text=str(value)),
                            location=SourceLocation(
                                sheet=sheet.title,
                                cell_range=cell.coordinate,
                            ),
                            metadata={
                                "sheet": sheet.title,
                                "cell": cell.coordinate,
                                "cached_value": _metadata_scalar(cached),
                            },
                        )
                    )

            self._append_drawings(sheet, elements)

        if not elements:
            raise IngestionError(
                code="DOCUMENT_HAS_NO_TEXT",
                message="No searchable cells were found in the workbook.",
            )

        return DocumentIR(
            parser_id=self.parser_id,
            source_filename=source.filename,
            media_type=source.media_type,
            title=Path(source.filename).stem or None,
            elements=elements,
            metadata={
                "engine": "openpyxl",
                "workbook_sheets": len(formula_book.worksheets),
                "processed_sheets": processed_sheets,
                "formula_cells": formula_count,
            },
        )

    @staticmethod
    def _sheet_has_content(sheet: Any) -> bool:
        for row in sheet.iter_rows(
            min_row=1,
            max_row=min(sheet.max_row, 200),
            min_col=1,
            max_col=min(sheet.max_column, 64),
        ):
            if any(cell.value not in (None, "") for cell in row):
                return True
        return False

    @staticmethod
    def _guard_sheet_size(sheet: Any) -> None:
        rows = max(int(sheet.max_row or 0), 0)
        columns = max(int(sheet.max_column or 0), 0)
        if rows > _MAX_USED_ROWS or columns > _MAX_USED_COLUMNS or rows * columns > _MAX_CELLS:
            raise IngestionError(
                code="DOCUMENT_TOO_COMPLEX",
                message="A workbook sheet exceeds the local ingestion cell limit.",
            )

    @staticmethod
    def _append_drawings(sheet: Any, elements: list[DocumentElement]) -> None:
        for index, image in enumerate(getattr(sheet, "_images", []) or [], start=1):
            anchor = _drawing_anchor(image)
            elements.append(
                DocumentElement(
                    id=_element_id(len(elements)),
                    kind=ElementKind.IMAGE,
                    order=len(elements),
                    image=ImagePayload(
                        asset_ref=f"xlsx:{sheet.title}:image:{index}",
                        caption=f"Embedded image {index} in sheet {sheet.title}",
                    ),
                    location=SourceLocation(sheet=sheet.title, cell_range=anchor),
                    metadata={"sheet": sheet.title, "image_index": index},
                )
            )
        for index, chart in enumerate(getattr(sheet, "_charts", []) or [], start=1):
            anchor = _drawing_anchor(chart)
            title = _chart_title(chart) or f"Chart {index} in sheet {sheet.title}"
            elements.append(
                DocumentElement(
                    id=_element_id(len(elements)),
                    kind=ElementKind.CHART,
                    order=len(elements),
                    image=ImagePayload(
                        asset_ref=f"xlsx:{sheet.title}:chart:{index}",
                        caption=title,
                    ),
                    location=SourceLocation(sheet=sheet.title, cell_range=anchor),
                    metadata={"sheet": sheet.title, "chart_index": index},
                )
            )


def _element_id(order: int) -> str:
    return f"e{order:06d}"


def _sheet_matrix(sheet: Any) -> tuple[int, list[str], list[list[str]]] | None:
    rows: list[tuple[int, list[str]]] = []
    for row_index, row in enumerate(
        sheet.iter_rows(
            min_row=1,
            max_row=min(sheet.max_row, _MAX_USED_ROWS),
            min_col=1,
            max_col=min(sheet.max_column, _MAX_USED_COLUMNS),
            values_only=True,
        ),
        start=1,
    ):
        values = [_display_value(value) for value in row]
        while values and values[-1] == "":
            values.pop()
        if values and any(value for value in values):
            rows.append((row_index, values))
    if not rows:
        return None

    header_row, headers = rows[0]
    width = max(len(values) for _, values in rows)
    headers = _pad(headers, width)
    if not any(headers):
        headers = [f"Column {index}" for index in range(1, width + 1)]
    data_rows = [_pad(values, width) for _, values in rows[1:]]
    return header_row, headers, data_rows


def _pad(values: list[str], width: int) -> list[str]:
    return [*values, *([""] * (width - len(values)))]


def _display_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date | time):
        return value.isoformat()
    return str(value).strip()


def _is_formula(cell: Any, value: Any) -> bool:
    return getattr(cell, "data_type", None) == "f" or (
        isinstance(value, str) and value.startswith("=")
    )


def _metadata_scalar(value: Any) -> str | int | float | bool | None:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return _display_value(value)


def _drawing_anchor(drawing: Any) -> str | None:
    anchor = getattr(drawing, "anchor", None)
    marker = getattr(anchor, "_from", None)
    if marker is None:
        return None
    try:
        return f"{get_column_letter(int(marker.col) + 1)}{int(marker.row) + 1}"
    except (AttributeError, TypeError, ValueError):
        return None


def _chart_title(chart: Any) -> str | None:
    title = getattr(chart, "title", None)
    if title is None:
        return None
    # openpyxl chart title is a rich object; stringifying it is noisy, so only accept direct text.
    if isinstance(title, str):
        return title.strip() or None
    return None
