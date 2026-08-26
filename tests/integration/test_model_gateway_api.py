from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from nexus_api.main import create_app
from nexus_core.config import Settings
from nexus_core.model_gateway.credentials import MemoryCredentialStore


def create_test_client(
    data_dir: Path,
    handler: httpx.MockTransport,
    credential_store: MemoryCredentialStore,
) -> TestClient:
    http_client = httpx.AsyncClient(transport=handler, follow_redirects=False)
    return TestClient(
        create_app(
            Settings(profile="test", data_dir=data_dir),
            credential_store=credential_store,
            model_http_client=http_client,
        ),
        raise_server_exceptions=False,
    )


def test_provider_credential_model_and_generation_flow(tmp_path: Path) -> None:
    credential = "test-" + uuid4().hex

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {credential}"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "model-alpha"}]})
        if request.url.path == "/v1/responses":
            return httpx.Response(
                200,
                json={
                    "output_text": "hello from gateway",
                    "usage": {"input_tokens": 2, "output_tokens": 4, "total_tokens": 6},
                },
            )
        raise AssertionError(f"unexpected outbound path {request.url.path}")

    store = MemoryCredentialStore()
    transport = httpx.MockTransport(handler)
    with create_test_client(tmp_path, transport, store) as client:
        provider_response = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Primary",
                "provider_type": "openai",
                "base_url": "https://models.example/v1",
            },
        )
        assert provider_response.status_code == 201
        provider = provider_response.json()
        provider_id = provider["id"]
        assert provider["has_credential"] is False
        assert "api_key" not in provider

        credential_response = client.put(
            f"/api/v1/model-providers/{provider_id}/credential",
            json={"api_key": credential},
        )
        assert credential_response.status_code == 200
        assert credential_response.json()["has_credential"] is True

        fetched = client.get(f"/api/v1/model-providers/{provider_id}").json()
        assert fetched["has_credential"] is True
        assert "api_key" not in fetched

        connection = client.post(f"/api/v1/model-providers/{provider_id}/test")
        assert connection.status_code == 200
        assert connection.json()["discovered_models"] == ["model-alpha"]

        model_response = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider_id,
                "model_key": "model-alpha",
                "display_name": "Model Alpha",
                "capabilities": {
                    "text_generation": True,
                    "streaming": True,
                    "embeddings": False,
                    "tools": True,
                    "structured_output": True,
                },
            },
        )
        assert model_response.status_code == 201
        model_id = model_response.json()["id"]

        settings = client.put(
            "/api/v1/model-settings",
            json={"default_generation_model_id": model_id},
        )
        assert settings.status_code == 200
        assert settings.json()["default_generation_model_id"] == model_id

        generated = client.post(
            "/api/v1/model-gateway/generate",
            json={"model_id": model_id, "input": "say hello"},
        )
        assert generated.status_code == 200
        assert generated.json()["text"] == "hello from gateway"
        assert generated.json()["usage"]["total_tokens"] == 6

    # The credential exists only in the injected credential store; the SQLite database must not
    # become a second secret store by accident.
    assert store.get(provider_id) == credential
    database_bytes = (tmp_path / "database" / "nexus-brain.db").read_bytes()
    assert credential.encode() not in database_bytes


def test_provider_credential_trims_surrounding_whitespace(tmp_path: Path) -> None:
    credential = "test-" + uuid4().hex
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": []}))

    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Whitespace Credential",
                "provider_type": "openai_compatible",
                "base_url": "https://models.example/v1",
                "requires_credential": True,
            },
        ).json()
        response = client.put(
            f"/api/v1/model-providers/{provider['id']}/credential",
            json={"api_key": f"  {credential}\n"},
        )

    assert response.status_code == 200
    assert store.get(provider["id"]) == credential


def test_model_gateway_stream_returns_normalized_ndjson(tmp_path: Path) -> None:
    chat_stream = "\n".join(
        [
            'data: {"choices":[{"delta":{"content":"A"}}]}',
            "",
            'data: {"choices":[{"delta":{"content":"B"}}]}',
            "",
            'data: {"choices":[],"usage":{"total_tokens":2}}',
            "",
            "data: [DONE]",
            "",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(200, text=chat_stream)
        return httpx.Response(200, json={"data": []})

    store = MemoryCredentialStore()
    transport = httpx.MockTransport(handler)
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "No Auth Test",
                "provider_type": "openai_compatible",
                "base_url": "https://models.example",
                "requires_credential": False,
            },
        ).json()
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "stream-model",
                "capabilities": {
                    "text_generation": True,
                    "streaming": True,
                    "embeddings": False,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()

    # Re-open against the same SQLite database to prove provider/model configuration persistence
    # while injecting a fresh outbound transport, just like an API process restart.
    with create_test_client(tmp_path, httpx.MockTransport(handler), store) as client:
        response = client.post(
            "/api/v1/model-gateway/stream",
            json={"model_id": model["id"], "input": "stream"},
        )
        assert response.status_code == 200
        events = [line for line in response.text.splitlines() if line]
        assert '"type":"delta","delta":"A"' in events[0]
        assert '"type":"delta","delta":"B"' in events[1]
        assert '"type":"usage"' in events[2]
        assert '"type":"completed"' in events[3]


def test_capability_binding_is_enforced(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Local",
                "provider_type": "openai_compatible",
                "base_url": "http://127.0.0.1:12345/v1",
                "requires_credential": False,
            },
        ).json()
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "embed-only",
                "capabilities": {
                    "text_generation": False,
                    "streaming": False,
                    "embeddings": True,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()

        invalid = client.put(
            "/api/v1/model-settings",
            json={"default_generation_model_id": model["id"]},
        )
        assert invalid.status_code == 409
        assert invalid.json()["error"]["code"] == "MODEL_CAPABILITY_REQUIRED"


def test_disabled_provider_cannot_be_bound_as_default(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Disabled Provider",
                "provider_type": "openai_compatible",
                "base_url": "http://127.0.0.1:12345/v1",
                "requires_credential": False,
            },
        ).json()
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "generation-model",
                "capabilities": {
                    "text_generation": True,
                    "streaming": False,
                    "embeddings": False,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()
        disabled = client.patch(
            f"/api/v1/model-providers/{provider['id']}",
            json={"enabled": False},
        )
        assert disabled.status_code == 200

        response = client.put(
            "/api/v1/model-settings",
            json={"default_generation_model_id": model["id"]},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "MODEL_PROVIDER_DISABLED"


def test_provider_management_supports_multiple_providers_and_rename(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        first = client.post(
            "/api/v1/model-providers",
            json={
                "name": "DeepSeek",
                "provider_type": "openai_compatible",
                "base_url": "https://api.deepseek.com",
            },
        ).json()
        second = client.post(
            "/api/v1/model-providers",
            json={
                "name": "OpenAI Main",
                "provider_type": "openai",
                "base_url": "https://api.openai.com/v1",
            },
        ).json()

        renamed = client.patch(
            f"/api/v1/model-providers/{first['id']}",
            json={"name": "DeepSeek Main", "enabled": False},
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "DeepSeek Main"
        assert renamed.json()["enabled"] is False

        providers = client.get("/api/v1/model-providers").json()["items"]
        by_id = {provider["id"]: provider for provider in providers}
        assert by_id[first["id"]]["name"] == "DeepSeek Main"
        assert by_id[second["id"]]["name"] == "OpenAI Main"
        assert by_id[second["id"]]["enabled"] is True


def test_model_management_supports_rename_disable_and_delete(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "DeepSeek",
                "provider_type": "openai_compatible",
                "base_url": "https://api.deepseek.com",
            },
        ).json()
        first = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "DEEPSEEK-V4-FLASH",
                "display_name": "First Test Entry",
                "capabilities": {
                    "text_generation": True,
                    "streaming": True,
                    "embeddings": False,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()
        second = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "deepseek-v4-flash",
                "display_name": "Second Test Entry",
                "capabilities": {
                    "text_generation": True,
                    "streaming": True,
                    "embeddings": False,
                    "tools": True,
                    "structured_output": True,
                },
            },
        ).json()

        updated = client.patch(
            f"/api/v1/models/{first['id']}",
            json={"display_name": "Legacy Test Entry", "enabled": False},
        )
        assert updated.status_code == 200
        assert updated.json()["display_name"] == "Legacy Test Entry"
        assert updated.json()["enabled"] is False
        assert updated.json()["model_key"] == "DEEPSEEK-V4-FLASH"

        removed = client.delete(f"/api/v1/models/{first['id']}")
        assert removed.status_code == 204
        remaining = client.get(
            "/api/v1/models",
            params={"provider_id": provider["id"]},
        ).json()["items"]
        assert [model["id"] for model in remaining] == [second["id"]]


def test_delete_default_model_clears_bindings_atomically(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Local Models",
                "provider_type": "openai_compatible",
                "base_url": "http://127.0.0.1:12345/v1",
                "requires_credential": False,
            },
        ).json()
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "dual-capability",
                "capabilities": {
                    "text_generation": True,
                    "streaming": False,
                    "embeddings": True,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()
        settings = client.put(
            "/api/v1/model-settings",
            json={
                "default_generation_model_id": model["id"],
                "default_embedding_model_id": model["id"],
            },
        )
        assert settings.status_code == 200

        removed = client.delete(f"/api/v1/models/{model['id']}")
        assert removed.status_code == 204
        after = client.get("/api/v1/model-settings").json()
        assert after["default_generation_model_id"] is None
        assert after["default_embedding_model_id"] is None


def test_provider_delete_requires_empty_registry_and_removes_credential(tmp_path: Path) -> None:
    credential = "test-" + uuid4().hex
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Disposable",
                "provider_type": "openai_compatible",
                "base_url": "https://models.example/v1",
            },
        ).json()
        client.put(
            f"/api/v1/model-providers/{provider['id']}/credential",
            json={"api_key": credential},
        )
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "temporary-model",
                "capabilities": {
                    "text_generation": True,
                    "streaming": False,
                    "embeddings": False,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()

        blocked = client.delete(f"/api/v1/model-providers/{provider['id']}")
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "MODEL_PROVIDER_HAS_MODELS"
        assert store.get(provider["id"]) == credential

        assert client.delete(f"/api/v1/models/{model['id']}").status_code == 204
        removed = client.delete(f"/api/v1/model-providers/{provider['id']}")
        assert removed.status_code == 204
        assert store.get(provider["id"]) is None
        assert client.get(f"/api/v1/model-providers/{provider['id']}").status_code == 404


def test_disabling_model_or_provider_clears_unusable_default_binding(tmp_path: Path) -> None:
    store = MemoryCredentialStore()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))
    with create_test_client(tmp_path, transport, store) as client:
        provider = client.post(
            "/api/v1/model-providers",
            json={
                "name": "Switchable",
                "provider_type": "openai_compatible",
                "base_url": "http://127.0.0.1:12345/v1",
                "requires_credential": False,
            },
        ).json()
        model = client.post(
            "/api/v1/models",
            json={
                "provider_id": provider["id"],
                "model_key": "switchable-model",
                "capabilities": {
                    "text_generation": True,
                    "streaming": False,
                    "embeddings": False,
                    "tools": False,
                    "structured_output": False,
                },
            },
        ).json()
        assert (
            client.put(
                "/api/v1/model-settings",
                json={"default_generation_model_id": model["id"]},
            ).status_code
            == 200
        )

        assert (
            client.patch(
                f"/api/v1/models/{model['id']}",
                json={"enabled": False},
            ).status_code
            == 200
        )
        assert client.get("/api/v1/model-settings").json()["default_generation_model_id"] is None

        enabled = client.patch(
            f"/api/v1/models/{model['id']}",
            json={"enabled": True},
        )
        assert enabled.status_code == 200
        assert (
            client.put(
                "/api/v1/model-settings",
                json={"default_generation_model_id": model["id"]},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/v1/model-providers/{provider['id']}",
                json={"enabled": False},
            ).status_code
            == 200
        )
        assert client.get("/api/v1/model-settings").json()["default_generation_model_id"] is None
