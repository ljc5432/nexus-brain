from __future__ import annotations

import re
from pathlib import Path

from nexus_core.knowledge.document_ir import (
    DocumentElement,
    DocumentIR,
    ElementKind,
    SourceLocation,
)
from nexus_core.knowledge.errors import IngestionError
from nexus_core.knowledge.parsers.base import DocumentParser, ParserInput
from nexus_core.knowledge.parsers.text_utils import decode_utf8, normalize_line

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_UNORDERED_LIST = re.compile(r"^[-*+]\s+(.+?)\s*$")
_ORDERED_LIST = re.compile(r"^\d+[.)]\s+(.+?)\s*$")
_CODE_FENCE = re.compile(r"^```\s*([A-Za-z0-9_+.-]*)\s*$")


class PlainTextParser(DocumentParser):
    parser_id = "plain-text-v1"
    supported_suffixes = frozenset({".txt"})

    def parse(self, source: ParserInput) -> DocumentIR:
        text = decode_utf8(source.content)
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        elements: list[DocumentElement] = []
        paragraph: list[str] = []
        paragraph_start = 1

        def flush(end_line: int) -> None:
            nonlocal paragraph
            if not paragraph:
                return
            value = " ".join(part for part in paragraph if part).strip()
            paragraph = []
            if not value:
                return
            elements.append(
                DocumentElement(
                    id=f"e{len(elements):06d}",
                    kind=ElementKind.PARAGRAPH,
                    order=len(elements),
                    text=value,
                    location=SourceLocation(start_line=paragraph_start, end_line=end_line),
                )
            )

        for line_no, raw_line in enumerate(lines, start=1):
            line = normalize_line(raw_line)
            if line:
                if not paragraph:
                    paragraph_start = line_no
                paragraph.append(line)
            else:
                flush(line_no - 1)
        flush(len(lines))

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
        )


class MarkdownParser(DocumentParser):
    parser_id = "markdown-structural-v1"
    supported_suffixes = frozenset({".md", ".markdown"})

    def parse(self, source: ParserInput) -> DocumentIR:
        text = decode_utf8(source.content)
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        elements: list[DocumentElement] = []
        paragraph: list[str] = []
        paragraph_start = 1
        code_lines: list[str] = []
        code_start = 1
        code_language = ""
        in_code = False

        def append_element(
            kind: ElementKind,
            value: str,
            *,
            start_line: int,
            end_line: int,
            level: int | None = None,
            metadata: dict[str, str | int | float | bool | None] | None = None,
        ) -> None:
            normalized = value.strip()
            if not normalized:
                return
            elements.append(
                DocumentElement(
                    id=f"e{len(elements):06d}",
                    kind=kind,
                    order=len(elements),
                    text=normalized,
                    level=level,
                    location=SourceLocation(start_line=start_line, end_line=end_line),
                    metadata=metadata or {},
                )
            )

        def flush_paragraph(end_line: int) -> None:
            nonlocal paragraph
            if not paragraph:
                return
            append_element(
                ElementKind.PARAGRAPH,
                " ".join(paragraph),
                start_line=paragraph_start,
                end_line=end_line,
            )
            paragraph = []

        for line_no, raw_line in enumerate(lines, start=1):
            fence = _CODE_FENCE.match(raw_line.strip())
            if in_code:
                if fence:
                    append_element(
                        ElementKind.CODE,
                        "\n".join(code_lines),
                        start_line=code_start,
                        end_line=line_no,
                        metadata={"language": code_language},
                    )
                    code_lines = []
                    code_language = ""
                    in_code = False
                else:
                    code_lines.append(raw_line.rstrip("\n"))
                continue

            if fence:
                flush_paragraph(line_no - 1)
                in_code = True
                code_language = fence.group(1)
                code_start = line_no
                continue

            line = normalize_line(raw_line)
            if not line:
                flush_paragraph(line_no - 1)
                continue

            heading = _HEADING.match(line)
            if heading:
                flush_paragraph(line_no - 1)
                append_element(
                    ElementKind.HEADING,
                    heading.group(2),
                    start_line=line_no,
                    end_line=line_no,
                    level=len(heading.group(1)),
                )
                continue

            list_match = _UNORDERED_LIST.match(line) or _ORDERED_LIST.match(line)
            if list_match:
                flush_paragraph(line_no - 1)
                append_element(
                    ElementKind.LIST_ITEM,
                    list_match.group(1),
                    start_line=line_no,
                    end_line=line_no,
                )
                continue

            if not paragraph:
                paragraph_start = line_no
            paragraph.append(line)

        if in_code:
            # An unterminated fence is still useful source content. Preserve it instead of dropping
            # the tail of the document; advanced Markdown parsing can report a warning later.
            append_element(
                ElementKind.CODE,
                "\n".join(code_lines),
                start_line=code_start,
                end_line=len(lines),
                metadata={"language": code_language, "unterminated_fence": True},
            )
        else:
            flush_paragraph(len(lines))

        if not elements:
            raise IngestionError(
                code="DOCUMENT_HAS_NO_TEXT",
                message="No extractable text was found in the document.",
            )
        title = next(
            (
                element.text
                for element in elements
                if element.kind == ElementKind.HEADING and element.level == 1
            ),
            None,
        )
        return DocumentIR(
            parser_id=self.parser_id,
            source_filename=source.filename,
            media_type=source.media_type,
            title=title or Path(source.filename).stem or None,
            elements=elements,
        )
