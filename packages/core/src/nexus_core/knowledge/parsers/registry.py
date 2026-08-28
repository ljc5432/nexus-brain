from __future__ import annotations

from collections.abc import Iterable

from nexus_core.knowledge.document_ir import DocumentIR
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parsers.base import DocumentParser, ParserInput


class ParserRegistry:
    """Resolve parsers by normalized suffix without exposing vendor parser types upstream."""

    def __init__(self, parsers: Iterable[DocumentParser] = ()) -> None:
        self._by_suffix: dict[str, DocumentParser] = {}
        for parser in parsers:
            self.register(parser)

    def register(self, parser: DocumentParser) -> None:
        if not parser.supported_suffixes:
            raise ValueError("a parser must declare at least one supported suffix")
        for raw_suffix in parser.supported_suffixes:
            suffix = self._normalize_suffix(raw_suffix)
            if suffix in self._by_suffix:
                owner = self._by_suffix[suffix]
                raise ValueError(
                    f"parser suffix {suffix!r} is already owned by {owner.parser_id!r}"
                )
            self._by_suffix[suffix] = parser

    def resolve(self, source: ParserInput) -> DocumentParser:
        parser = self._by_suffix.get(source.suffix)
        if parser is None:
            raise IngestionError(
                code="DOCUMENT_TYPE_UNSUPPORTED",
                message="No parser is registered for this document type.",
            )
        return parser

    def parse(self, source: ParserInput) -> DocumentIR:
        return self.resolve(source).parse(source)

    @property
    def supported_suffixes(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_suffix))

    @staticmethod
    def _normalize_suffix(suffix: str) -> str:
        value = suffix.casefold().strip()
        if not value.startswith("."):
            value = f".{value}"
        return value


def build_default_parser_registry() -> ParserRegistry:
    # Vendor engines stay behind adapters. Docling is lazily initialized only when PDF/DOCX is
    # actually ingested, while XLSX uses openpyxl for deterministic cell/formula preservation.
    from nexus_core.knowledge.parsers.docling import DoclingDocumentParser
    from nexus_core.knowledge.parsers.text import MarkdownParser, PlainTextParser
    from nexus_core.knowledge.parsers.xlsx import XlsxParser

    return ParserRegistry(
        [
            PlainTextParser(),
            MarkdownParser(),
            DoclingDocumentParser(),
            XlsxParser(),
        ]
    )
