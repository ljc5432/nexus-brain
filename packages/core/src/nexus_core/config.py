from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from nexus_core.paths import AppPaths

Profile = Literal["dev", "test", "prod"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Typed process configuration shared by API and worker.

    Model provider credentials are deliberately absent from process settings starting in S3. They
    live in the OS credential store and are loaded only inside the model gateway when needed.
    ``runtime_token`` remains an ephemeral secret injected by the Tauri supervisor for one desktop
    session and is never persisted to `.env`.
    """

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    profile: Profile = "dev"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=0, ge=0, le=65535)
    worker_host: str = "127.0.0.1"
    worker_port: int = Field(default=0, ge=0, le=65535)
    data_dir: Path | None = None
    log_level: LogLevel = "INFO"
    runtime_token: SecretStr | None = None
    qdrant_url: str | None = None
    ingestion_poll_interval_seconds: float = Field(default=0.75, ge=0.1, le=10.0)
    research_poll_interval_seconds: float = Field(default=0.75, ge=0.1, le=10.0)
    action_poll_interval_seconds: float = Field(default=0.75, ge=0.1, le=10.0)
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1_048_576, le=104_857_600)
    chunk_size_chars: int = Field(default=1800, ge=200, le=20_000)
    chunk_overlap_chars: int = Field(default=200, ge=0, le=5_000)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    model_max_concurrency: int = Field(default=4, ge=1, le=16)
    model_max_waiters: int = Field(default=16, ge=0, le=128)
    model_queue_timeout_seconds: float = Field(default=2.0, ge=0.05, le=30.0)
    ingestion_concurrency: int = Field(default=2, ge=1, le=4)
    ingestion_max_backlog: int = Field(default=64, ge=1, le=1024)
    upload_concurrency: int = Field(default=2, ge=1, le=4)
    assistant_concurrency: int = Field(default=8, ge=1, le=32)

    @field_validator("qdrant_url")
    @classmethod
    def validate_qdrant_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().rstrip("/")
        parts = urlsplit(cleaned)
        if parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("qdrant_url must be a loopback HTTP URL")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("qdrant_url must not contain credentials, query, or fragment")
        return cleaned

    @model_validator(mode="after")
    def validate_chunking(self) -> Settings:
        if self.chunk_overlap_chars >= self.chunk_size_chars:
            raise ValueError("chunk_overlap_chars must be smaller than chunk_size_chars")
        return self

    def app_paths(self) -> AppPaths:
        return AppPaths.resolve(self.data_dir)


class _ProductionSettings(Settings):
    """Production settings disable dotenv while retaining normal environment-variable sources."""

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # Production sidecars must not inherit a repository/current-directory .env file.
    # Runtime configuration is injected explicitly by the Desktop supervisor, while provider
    # credentials remain in the OS credential store. Development/test retain .env convenience.
    profile = os.environ.get("NEXUS_PROFILE", "dev").strip().lower()
    if profile == "prod":
        return _ProductionSettings()
    return Settings()
