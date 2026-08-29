from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ProviderType = Literal["openai", "openai_compatible"]
ModelRole = Literal["generation", "embedding"]


def normalize_provider_base_url(value: str) -> str:
    """Normalize and constrain provider URLs before outbound HTTP is ever attempted.

    Remote providers must use HTTPS. Plain HTTP is accepted only for loopback endpoints so a
    developer can run a local OpenAI-compatible server without weakening remote transport security.
    Credentials embedded in URLs are rejected because they are easy to leak through logs/UI.
    """

    cleaned = value.strip().rstrip("/")
    parts = urlsplit(cleaned)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("provider base URL must be an absolute HTTP(S) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("provider base URL must not embed credentials")
    if parts.query or parts.fragment:
        raise ValueError("provider base URL must not contain query parameters or fragments")

    loopback_hosts = {"localhost", "127.0.0.1", "::1"}
    if parts.scheme == "http" and parts.hostname.casefold() not in loopback_hosts:
        raise ValueError("remote provider base URLs must use HTTPS")

    # Keep an optional path such as /v1 for OpenAI-compatible servers while removing duplicate '/'.
    normalized_path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, normalized_path, "", ""))


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    provider_type: ProviderType
    base_url: str = Field(min_length=8, max_length=500)
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    requires_credential: bool = True

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("provider name cannot be blank")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def normalize_base_url(cls, value: str) -> str:
        return normalize_provider_base_url(value)

    @model_validator(mode="after")
    def enforce_openai_auth(self) -> ProviderCreate:
        if self.provider_type == "openai" and not self.requires_credential:
            raise ValueError("OpenAI providers require credentials")
        return self


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, min_length=8, max_length=500)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    requires_credential: bool | None = None
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("provider name cannot be blank")
        return cleaned

    @field_validator("base_url")
    @classmethod
    def normalize_base_url(cls, value: str | None) -> str | None:
        return None if value is None else normalize_provider_base_url(value)

    @model_validator(mode="after")
    def require_change(self) -> ProviderUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one provider field must be supplied")
        return self


class ProviderCredentialUpdate(BaseModel):
    api_key: SecretStr = Field(min_length=1, max_length=4096)


class ProviderRead(BaseModel):
    id: str
    name: str
    provider_type: ProviderType
    base_url: str
    timeout_seconds: int
    max_retries: int
    requires_credential: bool
    enabled: bool
    has_credential: bool


class ProviderList(BaseModel):
    items: list[ProviderRead]


class CredentialStatusRead(BaseModel):
    provider_id: str
    has_credential: bool


class ModelCapabilities(BaseModel):
    text_generation: bool = False
    streaming: bool = False
    embeddings: bool = False
    tools: bool = False
    structured_output: bool = False


class ModelCreate(BaseModel):
    provider_id: str
    model_key: str = Field(min_length=1, max_length=200)
    display_name: str | None = Field(default=None, max_length=200)
    capabilities: ModelCapabilities

    @field_validator("model_key")
    @classmethod
    def normalize_model_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("model key cannot be blank")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ModelUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    capabilities: ModelCapabilities | None = None
    enabled: bool | None = None

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def require_change(self) -> ModelUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one model field must be supplied")
        return self


class ModelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider_id: str
    model_key: str
    display_name: str | None
    capabilities: ModelCapabilities
    enabled: bool


class ModelList(BaseModel):
    items: list[ModelRead]


class ModelSettingsRead(BaseModel):
    default_generation_model_id: str | None
    default_embedding_model_id: str | None


class ModelSettingsUpdate(BaseModel):
    default_generation_model_id: str | None = None
    default_embedding_model_id: str | None = None

    @model_validator(mode="after")
    def require_change(self) -> ModelSettingsUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one model setting must be supplied")
        return self


class ProviderConnectivityRead(BaseModel):
    provider_id: str
    connected: bool
    discovered_models: list[str]


class UsageRead(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class GenerationRequest(BaseModel):
    model_id: str
    input: str = Field(min_length=1, max_length=200_000)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32_768)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)


class GenerationRead(BaseModel):
    text: str
    usage: UsageRead
    provider_request_id: str | None = None


@dataclass(frozen=True, slots=True)
class StructuredGenerationResult[StructuredOutputT: BaseModel]:
    output: StructuredOutputT
    usage: UsageRead
    provider_request_id: str | None = None


class EmbeddingRequest(BaseModel):
    model_id: str
    inputs: list[str] = Field(min_length=1, max_length=256)

    @field_validator("inputs")
    @classmethod
    def validate_inputs(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("embedding inputs cannot be blank")
        if sum(len(value) for value in values) > 500_000:
            raise ValueError("embedding request is too large")
        return values


class EmbeddingRead(BaseModel):
    vectors: list[list[float]]
    usage: UsageRead


class StreamEvent(BaseModel):
    type: Literal["delta", "usage", "completed", "error"]
    delta: str | None = None
    usage: UsageRead | None = None
    code: str | None = None
    message: str | None = None
