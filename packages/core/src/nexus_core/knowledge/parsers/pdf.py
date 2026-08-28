from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from nexus_core.knowledge.document_ir import (
    DocumentElement,
    DocumentIR,
    ElementKind,
    SourceLocation,
)
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parsers.base import DocumentParser, ParserInput
from nexus_core.knowledge.parsers.text_utils import normalize_text

MAX_PDF_PAGES = 500
MAX_EXTRACTED_CHARS = 5_000_000


class PdfTextParser(DocumentParser):
    """S4 compatibility PDF adapter with page provenance.

    This intentionally remains a text-layer parser. S4.5 Advanced PDF will replace/augment it with
    layout, table, formula, image and OCR elements behind the same parser contract.
    """

    parser_id = "pdf-pypdf-text-v1"
    supported_suffixes = frozenset({".pdf"})

    def parse(self, source: ParserInput) -> DocumentIR:
        try:
            reader = PdfReader(io.BytesIO(source.content), strict=False)
            if len(reader.pages) > MAX_PDF_PAGES:
                raise IngestionError(
                    code="DOCUMENT_TOO_COMPLEX",
                    message="The PDF contains too many pages for local ingestion.",
                )
            elements: list[DocumentElement] = []
            extracted_chars = 0
            for page_no, page in enumerate(reader.pages, start=1):
                page_text = page.extract_text() or ""
                extracted_chars += len(page_text)
                if extracted_chars > MAX_EXTRACTED_CHARS:
                    raise IngestionError(
                        code="DOCUMENT_TOO_COMPLEX",
                        message="The PDF expands beyond the local text extraction limit.",
                    )
                if not page_text.strip():
                    continue
                cleaned = normalize_text(page_text)
                for block in cleaned.split("\n\n"):
                    value = block.strip()
                    if not value:
                        continue
                    elements.append(
                        DocumentElement(
                            id=f"e{len(elements):06d}",
                            kind=ElementKind.PARAGRAPH,
                            order=len(elements),
                            text=value,
                            location=SourceLocation(page=page_no),
                        )
                    )
        except IngestionError:
            raise
        except (PdfReadError, ValueError, OSError) as error:
            raise IngestionError(
                code="DOCUMENT_PARSE_FAILED",
                message="The PDF could not be parsed.",
            ) from error

        if not elements:
            raise IngestionError(
                code="DOCUMENT_HAS_NO_TEXT",
                message="No extractable text was found in the document.",
            )
        return DocumentIR(
            parser_id=self.parser_id,
            source_filename=source.filename,
            media_type=source.media_type,
            title=Path(source.filename).stem or None,
            elements=elements,
            metadata={"pdf_pages": len(reader.pages)},
        )
