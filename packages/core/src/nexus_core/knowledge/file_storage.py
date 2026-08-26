from __future__ import annotations

import hashlib
import os
import re
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePath

from nexus_core.errors import ApiError

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
_SAFE_SUFFIX = re.compile(r"^\.[a-z0-9]{1,8}$")


@dataclass(frozen=True, slots=True)
class StoredFile:
    relative_path: str
    checksum: str
    size: int
    original_filename: str
    media_type: str


class KnowledgeFileStorage:
    """Persist untrusted uploads under generated document paths.

    The original filename is metadata only; it never participates in the physical path. This keeps
    path traversal and same-name collisions outside the storage boundary.
    """

    def __init__(self, root: Path, *, max_upload_bytes: int) -> None:
        self.root = root.resolve()
        self.max_upload_bytes = max_upload_bytes
        self.root.mkdir(parents=True, exist_ok=True)

    def validate_upload(
        self,
        filename: str | None,
        media_type: str | None,
        content: bytes,
    ) -> tuple[str, str]:
        if filename is None:
            raise ApiError(
                code="FILE_NAME_REQUIRED",
                message="The uploaded file needs a name.",
                status_code=422,
            )
        cleaned_name = PurePath(filename.replace("\\", "/")).name.strip()
        if not cleaned_name or any(ord(char) < 32 for char in cleaned_name):
            raise ApiError(
                code="FILE_NAME_INVALID",
                message="The uploaded filename is invalid.",
                status_code=422,
            )
        if not content:
            raise ApiError(
                code="FILE_EMPTY",
                message="The uploaded file is empty.",
                status_code=422,
            )
        if len(content) > self.max_upload_bytes:
            raise ApiError(
                code="FILE_TOO_LARGE",
                message="The uploaded file exceeds the configured local size limit.",
                status_code=413,
                details={"max_upload_bytes": self.max_upload_bytes},
            )

        suffix = Path(cleaned_name).suffix.casefold()
        if suffix not in ALLOWED_EXTENSIONS:
            raise ApiError(
                code="FILE_TYPE_UNSUPPORTED",
                message="Only TXT, Markdown and PDF files are supported in S4.",
                status_code=415,
            )
        if suffix == ".pdf" and not content.startswith(b"%PDF-"):
            raise ApiError(
                code="FILE_CONTENT_MISMATCH",
                message="The file extension does not match PDF content.",
                status_code=415,
            )
        if suffix in {".txt", ".md"} and b"\x00" in content[:8192]:
            raise ApiError(
                code="FILE_CONTENT_MISMATCH",
                message="The text upload appears to contain binary content.",
                status_code=415,
            )

        normalized_media_type = self._media_type_for_suffix(suffix)
        return cleaned_name, normalized_media_type

    def store(
        self,
        *,
        workspace_id: str,
        document_id: str,
        filename: str,
        media_type: str,
        content: bytes,
    ) -> StoredFile:
        suffix = Path(filename).suffix.casefold()
        safe_suffix = suffix if _SAFE_SUFFIX.fullmatch(suffix) else ""
        relative = Path(workspace_id) / document_id / f"source{safe_suffix}"
        destination = self._resolve(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)

        temporary = destination.with_name(f"{destination.name}.tmp")
        try:
            temporary.write_bytes(content)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

        return StoredFile(
            relative_path=relative.as_posix(),
            checksum=hashlib.sha256(content).hexdigest(),
            size=len(content),
            original_filename=filename,
            media_type=media_type,
        )

    def read(self, relative_path: str) -> bytes:
        path = self._resolve(Path(relative_path))
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_bytes()

    def absolute_path(self, relative_path: str) -> Path:
        return self._resolve(Path(relative_path))

    def delete(self, relative_path: str) -> None:
        path = self._resolve(Path(relative_path))
        path.unlink(missing_ok=True)
        parent = path.parent
        if parent != self.root:
            with suppress(OSError):
                parent.rmdir()

    def _resolve(self, relative: Path) -> Path:
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("file path escapes the knowledge storage root")
        return candidate

    @staticmethod
    def _media_type_for_suffix(suffix: str) -> str:
        if suffix == ".pdf":
            return "application/pdf"
        if suffix == ".md":
            return "text/markdown"
        return "text/plain"
