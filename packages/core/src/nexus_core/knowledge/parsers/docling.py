from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol
from xml.etree import ElementTree

from defusedxml import ElementTree as DefusedElementTree  # type: ignore[import-untyped]

from nexus_core.knowledge.document_ir import (
    BoundingBox,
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

_MAX_PDF_PAGES = 500
_MAX_DOCLING_INPUT_BYTES = 20 * 1024 * 1024
_OMML_NAMESPACE = "http://schemas.openxmlformats.org/officeDocument/2006/math"


class DoclingRuntime(Protocol):
    def convert(self, source: ParserInput, *, enable_ocr: bool) -> Any: ...


class _InstalledDoclingRuntime:
    """Lazy vendor bridge with explicit local model storage and adaptive OCR."""

    def __init__(self, artifacts_path: Path | None = None) -> None:
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption
        except ImportError as error:  # pragma: no cover - exercised on incomplete installs.
            raise IngestionError(
                code="DOCUMENT_ENGINE_UNAVAILABLE",
                message="The advanced document engine is not installed.",
            ) from error

        self._input_format = InputFormat
        self._pdf_pipeline_options = PdfPipelineOptions
        self._document_converter = DocumentConverter
        self._pdf_format_option = PdfFormatOption
        self._artifacts_path = artifacts_path
        self._converters: dict[bool, Any] = {}

    def _converter(self, *, enable_ocr: bool) -> Any:
        cached = self._converters.get(enable_ocr)
        if cached is not None:
            return cached

        pdf_options = self._pdf_pipeline_options(
            artifacts_path=self._artifacts_path,
            do_ocr=enable_ocr,
            do_table_structure=True,
            do_formula_enrichment=False,
            generate_page_images=False,
            generate_picture_images=False,
        )
        converter = self._document_converter(
            allowed_formats=[self._input_format.PDF, self._input_format.DOCX],
            format_options={
                self._input_format.PDF: self._pdf_format_option(pipeline_options=pdf_options),
            },
        )
        self._converters[enable_ocr] = converter
        return converter

    def convert(self, source: ParserInput, *, enable_ocr: bool) -> Any:
        from docling.datamodel.base_models import DocumentStream

        stream = DocumentStream(name=source.filename, stream=io.BytesIO(source.content))
        result = self._converter(enable_ocr=enable_ocr).convert(
            stream,
            raises_on_error=True,
            max_num_pages=_MAX_PDF_PAGES,
            max_file_size=_MAX_DOCLING_INPUT_BYTES,
        )
        return result.document


class DoclingDocumentParser(DocumentParser):
    """Advanced PDF/DOCX adapter that maps Docling's document model into Nexus Document IR."""

    parser_id = "docling-advanced-v1"
    supported_suffixes = frozenset({".pdf", ".docx"})

    def __init__(
        self,
        runtime_factory: Callable[[], DoclingRuntime] | None = None,
        artifacts_path: Path | None = None,
    ) -> None:
        self._runtime_factory: Callable[[], DoclingRuntime]
        if runtime_factory is None:
            if artifacts_path is None:
                from nexus_core.config import get_settings

                artifacts_path = get_settings().app_paths().models_dir / "docling"
            self._runtime_factory = lambda: _InstalledDoclingRuntime(artifacts_path)
        else:
            self._runtime_factory = runtime_factory
        self._runtime: DoclingRuntime | None = None

    def parse(self, source: ParserInput) -> DocumentIR:
        ocr_used = False
        try:
            if source.suffix == ".pdf":
                document = self._runtime_instance().convert(source, enable_ocr=False)
                elements = self._convert_document(document)
                if not _has_searchable_content(elements):
                    document = self._runtime_instance().convert(source, enable_ocr=True)
                    elements = self._convert_document(document)
                    ocr_used = True
            else:
                document = self._runtime_instance().convert(source, enable_ocr=False)
                elements = self._convert_document(document)
                self._append_missing_omml_formulas(source, elements)
        except IngestionError:
            raise
        except Exception as error:
            raise _classify_docling_error(error) from error

        if not elements:
            raise IngestionError(
                code="DOCUMENT_HAS_NO_TEXT",
                message="No searchable document elements were produced.",
            )

        title = next(
            (
                element.text
                for element in elements
                if element.kind == ElementKind.HEADING and element.level == 1 and element.text
            ),
            None,
        )
        return DocumentIR(
            parser_id=self.parser_id,
            source_filename=source.filename,
            media_type=source.media_type,
            title=title or Path(source.filename).stem or None,
            elements=elements,
            metadata={
                "engine": "docling",
                "advanced_layout": True,
                "ocr_enabled": ocr_used,
                "ocr_strategy": "fallback" if source.suffix == ".pdf" else "not_applicable",
            },
        )

    def _runtime_instance(self) -> DoclingRuntime:
        if self._runtime is None:
            self._runtime = self._runtime_factory()
        return self._runtime

    def _convert_document(self, document: Any) -> list[DocumentElement]:
        elements: list[DocumentElement] = []
        for item, depth in document.iterate_items(traverse_pictures=True):
            label = _label_value(getattr(item, "label", None))
            if label in {"page_header", "page_footer"}:
                continue
            element = self._convert_item(document, item, depth, len(elements), label)
            if element is not None:
                elements.append(element)
        return elements

    def _convert_item(
        self,
        document: Any,
        item: Any,
        depth: int,
        order: int,
        label: str,
    ) -> DocumentElement | None:
        location = _source_location(item)
        metadata: dict[str, str | int | float | bool | None] = {
            "docling_label": label or None,
            "docling_ref": str(getattr(item, "self_ref", "")) or None,
            "hierarchy_depth": int(depth),
        }

        if label in {"title", "section_header"}:
            text = _text_value(item)
            if not text:
                return None
            raw_level = getattr(item, "level", None)
            level = 1 if label == "title" else _clamp_heading_level(raw_level or depth or 2)
            return DocumentElement(
                id=_element_id(order),
                kind=ElementKind.HEADING,
                order=order,
                text=text,
                level=level,
                location=location,
                metadata=metadata,
            )

        if label == "list_item":
            text = _text_value(item)
            if not text:
                return None
            return DocumentElement(
                id=_element_id(order),
                kind=ElementKind.LIST_ITEM,
                order=order,
                text=text,
                location=location,
                metadata=metadata,
            )

        if label == "code":
            text = _text_value(item)
            if not text:
                return None
            language = _nested_attr(item, "meta", "code", "language") or getattr(
                item, "code_language", None
            )
            if language is not None:
                metadata["language"] = str(getattr(language, "value", language))
            return DocumentElement(
                id=_element_id(order),
                kind=ElementKind.CODE,
                order=order,
                text=text,
                location=location,
                metadata=metadata,
            )

        if label == "formula":
            latex = _text_value(item)
            source_text = str(getattr(item, "orig", "") or "").strip() or None
            if not (latex or source_text):
                return None
            return DocumentElement(
                id=_element_id(order),
                kind=ElementKind.FORMULA,
                order=order,
                formula=FormulaPayload(latex=latex or None, source_text=source_text),
                location=location,
                metadata=metadata,
            )

        if label == "table" or hasattr(item, "export_to_dataframe"):
            table = _table_payload(document, item)
            if table is None:
                return None
            return DocumentElement(
                id=_element_id(order),
                kind=ElementKind.TABLE,
                order=order,
                table=table,
                location=location,
                metadata=metadata,
            )

        if label in {"picture", "chart"} or hasattr(item, "caption_text"):
            caption = _picture_caption(document, item)
            description = _picture_description(item)
            if not (caption or description):
                # Preserve a structural marker without inventing image semantics.
                caption = "Document image"
            kind = ElementKind.CHART if label == "chart" else ElementKind.IMAGE
            return DocumentElement(
                id=_element_id(order),
                kind=kind,
                order=order,
                image=ImagePayload(
                    asset_ref=f"docling:{getattr(item, 'self_ref', order)}",
                    caption=caption,
                    description=description,
                ),
                location=location,
                metadata=metadata,
            )

        text = _text_value(item)
        if not text:
            return None
        return DocumentElement(
            id=_element_id(order),
            kind=ElementKind.PARAGRAPH,
            order=order,
            text=text,
            location=location,
            metadata=metadata,
        )

    @staticmethod
    def _append_missing_omml_formulas(
        source: ParserInput,
        elements: list[DocumentElement],
    ) -> None:
        formulas = _extract_docx_omml(source.content)
        if not formulas:
            return
        existing = {
            (element.formula.source_text or element.formula.latex or "").replace(" ", "")
            for element in elements
            if element.kind == ElementKind.FORMULA and element.formula is not None
        }
        for source_text, raw_omml in formulas:
            normalized = source_text.replace(" ", "")
            if normalized and normalized in existing:
                continue
            order = len(elements)
            elements.append(
                DocumentElement(
                    id=_element_id(order),
                    kind=ElementKind.FORMULA,
                    order=order,
                    formula=FormulaPayload(
                        omml=raw_omml,
                        source_text=source_text or None,
                    ),
                    metadata={"source": "docx-omml-fallback"},
                )
            )
            if normalized:
                existing.add(normalized)


def _has_searchable_content(elements: list[DocumentElement]) -> bool:
    searchable = 0
    for element in elements:
        if element.kind in {ElementKind.IMAGE, ElementKind.CHART}:
            continue
        rendered = DocumentIR.render_element(element).strip()
        searchable += len(rendered)
        if searchable >= 80:
            return True
    return False


def _classify_docling_error(error: Exception) -> IngestionError:
    chain = list(_exception_chain(error))
    names = {type(item).__name__ for item in chain}
    messages = " ".join(str(item) for item in chain).casefold()

    if {"DownloadFileException", "SSLError", "MaxRetryError"} & names:
        return IngestionError(
            code="DOCUMENT_MODEL_DOWNLOAD_FAILED",
            message=(
                "Document model artifacts could not be downloaded. "
                "Prefetch the Docling models into the Nexus-Brain model directory and retry."
            ),
            retryable=False,
        )
    if "artifacts_path" in messages or (
        "model" in messages and ("not found" in messages or "missing" in messages)
    ):
        return IngestionError(
            code="DOCUMENT_MODEL_UNAVAILABLE",
            message=(
                "Required local document models are unavailable. "
                "Install the Docling model artifacts and retry."
            ),
            retryable=False,
        )
    if "encrypted" in messages or "password" in messages:
        return IngestionError(
            code="DOCUMENT_PDF_ENCRYPTED",
            message="Encrypted or password-protected PDFs are not supported yet.",
            retryable=False,
        )
    return IngestionError(
        code="DOCUMENT_ENGINE_FAILED",
        message="The advanced document engine could not parse this document.",
        retryable=False,
    )


def _exception_chain(error: BaseException) -> Iterator[BaseException]:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _element_id(order: int) -> str:
    return f"e{order:06d}"


def _clamp_heading_level(value: Any) -> int:
    try:
        level = int(value)
    except (TypeError, ValueError):
        level = 2
    return min(max(level, 1), 6)


def _label_value(label: Any) -> str:
    if label is None:
        return ""
    return str(getattr(label, "value", label)).casefold()


def _text_value(item: Any) -> str:
    return str(getattr(item, "text", "") or getattr(item, "orig", "") or "").strip()


def _source_location(item: Any) -> SourceLocation:
    provenance = list(getattr(item, "prov", None) or [])
    if not provenance:
        return SourceLocation()
    prov = provenance[0]
    page_no = getattr(prov, "page_no", None)
    bbox = getattr(prov, "bbox", None)
    nexus_bbox = None
    if bbox is not None:
        try:
            nexus_bbox = BoundingBox(
                left=float(bbox.l),
                top=float(bbox.t),
                right=float(bbox.r),
                bottom=float(bbox.b),
                coord_origin=str(getattr(getattr(bbox, "coord_origin", None), "value", "") or "")
                or None,
            )
        except (TypeError, ValueError):
            nexus_bbox = None
    return SourceLocation(
        page=int(page_no) if page_no else None,
        bbox=nexus_bbox,
    )


def _table_payload(document: Any, item: Any) -> TablePayload | None:
    try:
        frame = item.export_to_dataframe(doc=document)
    except TypeError:
        frame = item.export_to_dataframe()
    except Exception:
        return None

    headers = [_cell_text(value) for value in list(frame.columns)]
    rows = [
        [_cell_text(value) for value in row] for row in frame.itertuples(index=False, name=None)
    ]
    caption = None
    caption_method = getattr(item, "caption_text", None)
    if callable(caption_method):
        try:
            caption = str(caption_method(document) or "").strip() or None
        except Exception:
            caption = None
    if not headers and not rows:
        return None
    return TablePayload(caption=caption, headers=headers, rows=rows)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _picture_caption(document: Any, item: Any) -> str | None:
    method = getattr(item, "caption_text", None)
    if not callable(method):
        return None
    try:
        return str(method(document) or "").strip() or None
    except Exception:
        return None


def _picture_description(item: Any) -> str | None:
    value = _nested_attr(item, "meta", "description", "text")
    if value:
        return str(value).strip() or None
    for annotation in getattr(item, "annotations", None) or []:
        text = getattr(annotation, "text", None)
        if text:
            return str(text).strip() or None
    return None


def _nested_attr(value: Any, *names: str) -> Any:
    current = value
    for name in names:
        if current is None:
            return None
        current = getattr(current, name, None)
    return current


def _extract_docx_omml(content: bytes) -> list[tuple[str, str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError):
        return []

    try:
        root = DefusedElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []

    formula_tag = f"{{{_OMML_NAMESPACE}}}oMath"
    text_tag = f"{{{_OMML_NAMESPACE}}}t"
    formulas: list[tuple[str, str]] = []
    for formula in root.iter(formula_tag):
        source_text = "".join(
            node.text or "" for node in formula.iter(text_tag) if node.text
        ).strip()
        raw_omml = ElementTree.tostring(formula, encoding="unicode")
        formulas.append((source_text, raw_omml))
    return formulas
