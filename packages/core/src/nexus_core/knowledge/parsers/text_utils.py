from __future__ import annotations

import re

from nexus_core.knowledge.errors import IngestionError

_SPACE_RUN = re.compile(r"[ \t]+")


def decode_utf8(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise IngestionError(
            code="DOCUMENT_ENCODING_UNSUPPORTED",
            message="TXT and Markdown files must use UTF-8 encoding.",
        ) from error


def normalize_line(line: str) -> str:
    return _SPACE_RUN.sub(" ", line.replace("\x00", "")).strip()


def normalize_text(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    normalized = [normalize_line(line) for line in lines]
    blocks: list[str] = []
    current: list[str] = []
    for line in normalized:
        if line:
            current.append(line)
            continue
        if current:
            blocks.append(" ".join(current))
            current = []
    if current:
        blocks.append(" ".join(current))
    cleaned = "\n\n".join(blocks).strip()
    if not cleaned:
        raise IngestionError(
            code="DOCUMENT_HAS_NO_TEXT",
            message="No extractable text was found in the document.",
        )
    return cleaned
