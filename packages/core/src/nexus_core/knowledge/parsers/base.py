from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from nexus_core.knowledge.document_ir import DocumentIR


@dataclass(frozen=True, slots=True)
class ParserInput:
    filename: str
    media_type: str
    content: bytes

    @property
    def suffix(self) -> str:
        return Path(self.filename).suffix.casefold()


class DocumentParser(ABC):
    """Adapter contract implemented by every document parser."""

    parser_id: ClassVar[str]
    supported_suffixes: ClassVar[frozenset[str]]

    @abstractmethod
    def parse(self, source: ParserInput) -> DocumentIR:
        raise NotImplementedError
