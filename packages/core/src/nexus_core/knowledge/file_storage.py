from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePath

from nexus_core.errors import ApiError

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx", ".xlsx"}
_SAFE_SUFFIX = re.compile(r"^\.[a-z0-9]{1,8}$")
_DOCUMENT_IR_RELATIVE = Path("derived") / "document-ir.json"
_CHUNK_PLAN_RELATIVE = Path("derived") / "chunk-plan.json"
_QUALITY_REPORT_RELATIVE = Path("derived") / "quality-report.json"
_OFFICE_MAX_ENTRIES = 10_000
_OFFICE_MAX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024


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
                message="Only TXT, Markdown, PDF, DOCX and XLSX files are supported.",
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
        if suffix in {".docx", ".xlsx"}:
            self._validate_office_archive(suffix, content)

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

    def store_document_ir(
        self,
        *,
        workspace_id: str,
        document_id: str,
        payload: str,
    ) -> str:
        """Atomically persist the parser-neutral IR as a rebuildable derived artifact."""

        relative = Path(workspace_id) / document_id / _DOCUMENT_IR_RELATIVE
        destination = self._resolve(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f"{destination.name}.tmp")
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return relative.as_posix()

    def read_document_ir(self, *, workspace_id: str, document_id: str) -> str:
        path = self._resolve(Path(workspace_id) / document_id / _DOCUMENT_IR_RELATIVE)
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_text(encoding="utf-8")

    def delete_document_ir(self, *, workspace_id: str, document_id: str) -> None:
        relative = Path(workspace_id) / document_id / _DOCUMENT_IR_RELATIVE
        self.delete(relative.as_posix())

    def store_chunk_plan(
        self,
        *,
        workspace_id: str,
        document_id: str,
        payload: str,
    ) -> str:
        """Atomically persist the structure-aware chunk plan for inspection and evaluation."""

        relative = Path(workspace_id) / document_id / _CHUNK_PLAN_RELATIVE
        destination = self._resolve(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f"{destination.name}.tmp")
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return relative.as_posix()

    def read_chunk_plan(self, *, workspace_id: str, document_id: str) -> str:
        path = self._resolve(Path(workspace_id) / document_id / _CHUNK_PLAN_RELATIVE)
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_text(encoding="utf-8")

    def delete_chunk_plan(self, *, workspace_id: str, document_id: str) -> None:
        relative = Path(workspace_id) / document_id / _CHUNK_PLAN_RELATIVE
        self.delete(relative.as_posix())

    def store_quality_report(
        self,
        *,
        workspace_id: str,
        document_id: str,
        payload: str,
    ) -> str:
        """Atomically persist deterministic ingestion-quality metrics for inspection."""

        relative = Path(workspace_id) / document_id / _QUALITY_REPORT_RELATIVE
        destination = self._resolve(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f"{destination.name}.tmp")
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return relative.as_posix()

    def read_quality_report(self, *, workspace_id: str, document_id: str) -> str:
        path = self._resolve(Path(workspace_id) / document_id / _QUALITY_REPORT_RELATIVE)
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_text(encoding="utf-8")

    def delete_quality_report(self, *, workspace_id: str, document_id: str) -> None:
        relative = Path(workspace_id) / document_id / _QUALITY_REPORT_RELATIVE
        self.delete(relative.as_posix())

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
        self._prune_empty_parents(path.parent)

    def _prune_empty_parents(self, start: Path) -> None:
        current = start
        while current != self.root and self.root in current.parents:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent

    def _resolve(self, relative: Path) -> Path:
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("file path escapes the knowledge storage root")
        return candidate

    @staticmethod
    def _media_type_for_suffix(suffix: str) -> str:
        if suffix == ".pdf":
            return "application/pdf"
        if suffix == ".docx":
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if suffix == ".xlsx":
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if suffix == ".md":
            return "text/markdown"
        return "text/plain"

    @staticmethod
    def _validate_office_archive(suffix: str, content: bytes) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                infos = archive.infolist()
                if len(infos) > _OFFICE_MAX_ENTRIES:
                    raise ApiError(
                        code="FILE_ARCHIVE_TOO_COMPLEX",
                        message="The Office document contains too many archive entries.",
                        status_code=413,
                    )
                expanded = sum(max(info.file_size, 0) for info in infos)
                if expanded > _OFFICE_MAX_UNCOMPRESSED_BYTES:
                    raise ApiError(
                        code="FILE_ARCHIVE_TOO_COMPLEX",
                        message="The Office document expands beyond the local safety limit.",
                        status_code=413,
                    )
                names = {info.filename for info in infos}
        except ApiError:
            raise
        except (zipfile.BadZipFile, OSError):
            raise ApiError(
                code="FILE_CONTENT_MISMATCH",
                message="The Office document is not a valid OOXML archive.",
                status_code=415,
            ) from None

        required = {
            ".docx": "word/document.xml",
            ".xlsx": "xl/workbook.xml",
        }[suffix]
        if "[Content_Types].xml" not in names or required not in names:
            raise ApiError(
                code="FILE_CONTENT_MISMATCH",
                message="The file extension does not match the Office document content.",
                status_code=415,
            )
