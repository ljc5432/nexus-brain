from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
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

    def app_paths(self) -> AppPaths:
        return AppPaths.resolve(self.data_dir)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
