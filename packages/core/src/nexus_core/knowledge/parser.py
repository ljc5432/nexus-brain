from __future__ import annotations

from pathlib import Path

from nexus_core.knowledge.document_ir import DocumentIR
from nexus_core.knowledge.parsers import ParserInput, ParserRegistry, build_default_parser_registry
from nexus_core.knowledge.parsers.text_utils import normalize_text

_DEFAULT_REGISTRY: ParserRegistry | None = None


def default_parser_registry() -> ParserRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = build_default_parser_registry()
    return _DEFAULT_REGISTRY


def parse_document_ir(
    filename: str,
    content: bytes,
    *,
    media_type: str | None = None,
    registry: ParserRegistry | None = None,
) -> DocumentIR:
    source = ParserInput(
        filename=filename,
        media_type=media_type or _media_type_for_filename(filename),
        content=content,
    )
    return (registry or default_parser_registry()).parse(source)


def parse_document(filename: str, content: bytes) -> str:
    """Backward-compatible text view for callers not yet upgraded to DocumentIR."""

    return parse_document_ir(filename, content).to_search_text()


def clean_text(text: str) -> str:
    """Compatibility helper retained for tests/extensions built on the S4 parser facade."""

    return normalize_text(text)


def _media_type_for_filename(filename: str) -> str:
    suffix = Path(filename).suffix.casefold()
    if suffix == ".pdf":
        return "application/pdf"
    if suffix == ".docx":
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if suffix == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if suffix in {".md", ".markdown"}:
        return "text/markdown"
    return "text/plain"
