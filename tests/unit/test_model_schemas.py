import pytest
from nexus_core.model_gateway.schemas import ModelSettingsUpdate, ProviderCreate
from pydantic import ValidationError


def test_remote_provider_requires_https() -> None:
    with pytest.raises(ValidationError):
        ProviderCreate(
            name="Remote",
            provider_type="openai_compatible",
            base_url="http://models.example/v1",
            requires_credential=False,
        )


def test_loopback_http_provider_is_allowed() -> None:
    provider = ProviderCreate(
        name="Local",
        provider_type="openai_compatible",
        base_url="http://127.0.0.1:11434/v1/",
        requires_credential=False,
    )
    assert provider.base_url == "http://127.0.0.1:11434/v1"


def test_provider_rejects_embedded_credentials() -> None:
    userinfo = ":".join(("test-user", "credential-placeholder"))
    unsafe_url = f"https://{userinfo}@example.com/v1"

    with pytest.raises(ValueError):
        ProviderCreate(
            name="Unsafe Provider",
            provider_type="openai_compatible",
            base_url=unsafe_url,
        )


def test_model_settings_update_requires_a_field() -> None:
    with pytest.raises(ValidationError):
        ModelSettingsUpdate()
