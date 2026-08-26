from __future__ import annotations

import io
import re
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from nexus_core.knowledge.errors import IngestionError

_SPACE_RUN = re.compile(r"[ \t]+")
_BLANK_RUN = re.compile(r"\n{3,}")
MAX_PDF_PAGES = 500
MAX_EXTRACTED_CHARS = 5_000_000


def parse_document(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.casefold()
    if suffix in {".txt", ".md"}:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise IngestionError(
                code="DOCUMENT_ENCODING_UNSUPPORTED",
                message="TXT and Markdown files must use UTF-8 encoding.",
            ) from error
        return clean_text(text)

    if suffix == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(content), strict=False)
            if len(reader.pages) > MAX_PDF_PAGES:
                raise IngestionError(
                    code="DOCUMENT_TOO_COMPLEX",
                    message="The PDF contains too many pages for local ingestion.",
                )
            pages: list[str] = []
            extracted_chars = 0
            for page in reader.pages:
                page_text = page.extract_text() or ""
                extracted_chars += len(page_text)
                if extracted_chars > MAX_EXTRACTED_CHARS:
                    raise IngestionError(
                        code="DOCUMENT_TOO_COMPLEX",
                        message="The PDF expands beyond the local text extraction limit.",
                    )
                pages.append(page_text)
        except IngestionError:
            raise
        except (PdfReadError, ValueError, OSError) as error:
            raise IngestionError(
                code="DOCUMENT_PARSE_FAILED",
                message="The PDF could not be parsed.",
            ) from error
        return clean_text("\n\n".join(pages))

    raise IngestionError(
        code="DOCUMENT_TYPE_UNSUPPORTED",
        message="No parser is registered for this document type.",
    )


def clean_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [_SPACE_RUN.sub(" ", line).strip() for line in normalized.split("\n")]
    cleaned = _BLANK_RUN.sub("\n\n", "\n".join(lines)).strip()
    if not cleaned:
        raise IngestionError(
            code="DOCUMENT_HAS_NO_TEXT",
            message="No extractable text was found in the document.",
        )
    return cleaned
