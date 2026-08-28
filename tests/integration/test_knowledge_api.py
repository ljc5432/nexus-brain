from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.model_gateway.credentials import MemoryCredentialStore


def create_client(data_dir: Path) -> TestClient:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    return TestClient(
        create_app(
            Settings(profile="test", data_dir=data_dir, max_upload_bytes=1024 * 1024),
            credential_store=MemoryCredentialStore(),
            model_http_client=httpx.AsyncClient(transport=transport),
        ),
        raise_server_exceptions=False,
    )


def create_workspace(client: TestClient, name: str) -> str:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201
    return str(response.json()["id"])


def test_upload_creates_document_file_and_durable_job(tmp_path: Path) -> None:
    with create_client(tmp_path) as client:
        workspace_id = create_workspace(client, "Knowledge")
        response = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": workspace_id},
            files={"file": ("notes.md", b"# Notes\n\nKnowledge ingestion works.", "text/markdown")},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["document"]["status"] == "pending"
        assert body["job"]["status"] == "pending"
        assert body["job"]["job_type"] == "ingest"

        documents = client.get("/api/v1/documents", params={"workspace_id": workspace_id})
        assert documents.status_code == 200
        assert len(documents.json()["items"]) == 1

        source_files = list((tmp_path / "files" / workspace_id).rglob("source.md"))
        assert len(source_files) == 1
        assert source_files[0].read_text(encoding="utf-8").startswith("# Notes")


def test_duplicate_is_scoped_to_workspace(tmp_path: Path) -> None:
    content = b"same content"
    with create_client(tmp_path) as client:
        first_workspace = create_workspace(client, "One")
        second_workspace = create_workspace(client, "Two")

        first = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": first_workspace},
            files={"file": ("same.txt", content, "text/plain")},
        )
        assert first.status_code == 201
        duplicate = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": first_workspace},
            files={"file": ("copy.txt", content, "text/plain")},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "DOCUMENT_DUPLICATE"

        other_workspace = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": second_workspace},
            files={"file": ("same.txt", content, "text/plain")},
        )
        assert other_workspace.status_code == 201


def test_upload_policy_rejects_unsupported_content(tmp_path: Path) -> None:
    with create_client(tmp_path) as client:
        workspace_id = create_workspace(client, "Policy")
        unsupported = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": workspace_id},
            files={"file": ("bad.exe", b"content", "application/octet-stream")},
        )
        assert unsupported.status_code == 415
        assert unsupported.json()["error"]["code"] == "FILE_TYPE_UNSUPPORTED"

        fake_pdf = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": workspace_id},
            files={"file": ("fake.pdf", b"plain text", "application/pdf")},
        )
        assert fake_pdf.status_code == 415
        assert fake_pdf.json()["error"]["code"] == "FILE_CONTENT_MISMATCH"


def test_document_inspector_returns_persisted_ir_chunk_plan_and_quality(tmp_path: Path) -> None:
    from nexus_core.knowledge.document_ir import DocumentElement, DocumentIR, ElementKind
    from nexus_core.knowledge.file_storage import KnowledgeFileStorage
    from nexus_core.knowledge.quality import evaluate_ingestion_quality
    from nexus_core.knowledge.structured_chunker import build_chunk_plan

    with create_client(tmp_path) as client:
        workspace_id = create_workspace(client, "Inspector")
        uploaded = client.post(
            "/api/v1/documents/upload",
            data={"workspace_id": workspace_id},
            files={"file": ("inspect.txt", b"Inspector source", "text/plain")},
        )
        assert uploaded.status_code == 201
        document_id = str(uploaded.json()["document"]["id"])

        document_ir = DocumentIR(
            parser_id="inspector-test",
            source_filename="inspect.txt",
            media_type="text/plain",
            elements=[
                DocumentElement(
                    id="e000000",
                    kind=ElementKind.PARAGRAPH,
                    order=0,
                    text="Inspector source",
                )
            ],
        )
        chunk_plan = build_chunk_plan(document_ir, chunk_size=500, overlap=50)
        quality = evaluate_ingestion_quality(document_ir, chunk_plan)
        files = KnowledgeFileStorage(tmp_path / "files", max_upload_bytes=1024 * 1024)
        files.store_document_ir(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=document_ir.model_dump_json(indent=2),
        )
        files.store_chunk_plan(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=json.dumps(chunk_plan.as_dict()),
        )
        files.store_quality_report(
            workspace_id=workspace_id,
            document_id=document_id,
            payload=quality.model_dump_json(indent=2),
        )

        response = client.get(f"/api/v1/documents/{document_id}/inspector")

        assert response.status_code == 200
        body = response.json()
        assert body["overview"]["parser_id"] == "inspector-test"
        assert body["overview"]["chunk_strategy"] == "structure-aware-v2"
        assert body["structure"]["elements"][0]["kind"] == "paragraph"
        assert body["quality"]["status"] == "pass"
