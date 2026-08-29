from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_path


@dataclass(frozen=True, slots=True)
class AppPaths:
    root: Path
    config_dir: Path
    database_dir: Path
    files_dir: Path
    artifacts_dir: Path
    vector_dir: Path
    models_dir: Path
    logs_dir: Path
    diagnostics_dir: Path
    runtime_dir: Path

    @classmethod
    def resolve(cls, data_dir: Path | None = None) -> AppPaths:
        root = (
            data_dir.expanduser().resolve()
            if data_dir is not None
            else user_data_path("Nexus-Brain", "Nexus-Brain", roaming=False).resolve()
        )
        return cls(
            root=root,
            config_dir=root / "config",
            database_dir=root / "database",
            files_dir=root / "files",
            artifacts_dir=root / "artifacts",
            vector_dir=root / "vector",
            models_dir=root / "models",
            logs_dir=root / "logs",
            diagnostics_dir=root / "diagnostics",
            runtime_dir=root / "runtime",
        )

    def ensure(self) -> None:
        for directory in (
            self.root,
            self.config_dir,
            self.database_dir,
            self.files_dir,
            self.artifacts_dir,
            self.vector_dir,
            self.models_dir,
            self.logs_dir,
            self.diagnostics_dir,
            self.runtime_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
