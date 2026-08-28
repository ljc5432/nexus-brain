from __future__ import annotations

import io
import zipfile

import pytest
from nexus_core.errors import ApiError
from nexus_core.knowledge.file_storage import KnowledgeFileStorage


def _ooxml(required_path: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(required_path, "<root/>")
    return buffer.getvalue()


def test_upload_policy_accepts_real_docx_and_xlsx_containers(tmp_path) -> None:
    storage = KnowledgeFileStorage(tmp_path / "files", max_upload_bytes=1024 * 1024)

    docx_name, docx_media = storage.validate_upload(
        "report.docx",
        None,
        _ooxml("word/document.xml"),
    )
    xlsx_name, xlsx_media = storage.validate_upload(
        "data.xlsx",
        None,
        _ooxml("xl/workbook.xml"),
    )

    assert docx_name == "report.docx"
    assert docx_media.endswith("wordprocessingml.document")
    assert xlsx_name == "data.xlsx"
    assert xlsx_media.endswith("spreadsheetml.sheet")


def test_upload_policy_rejects_spoofed_office_archives(tmp_path) -> None:
    storage = KnowledgeFileStorage(tmp_path / "files", max_upload_bytes=1024 * 1024)

    with pytest.raises(ApiError) as not_zip:
        storage.validate_upload("report.docx", None, b"not a zip")
    assert not_zip.value.code == "FILE_CONTENT_MISMATCH"

    with pytest.raises(ApiError) as wrong_container:
        storage.validate_upload(
            "report.docx",
            None,
            _ooxml("xl/workbook.xml"),
        )
    assert wrong_container.value.code == "FILE_CONTENT_MISMATCH"
