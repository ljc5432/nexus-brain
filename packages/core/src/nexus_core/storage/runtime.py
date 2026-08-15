from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from nexus_core.storage.database import create_sqlite_engine
from nexus_core.storage.migration import run_migrations


@dataclass(frozen=True, slots=True)
class StorageStatus:
    ready: bool
    database_path: str
    journal_mode: str
    foreign_keys: bool
    migration_revision: str | None


class StorageRuntime:
    """Own the SQLite engine for one API process lifetime."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.engine: Engine = create_sqlite_engine(database_path)
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

    def initialize(self) -> None:
        """Run idempotent migrations before the API reports itself ready."""

        run_migrations(self.engine)
        # Fail startup immediately when the migrated database cannot be read.
        if not self.ping():
            raise RuntimeError("SQLite readiness probe failed after migration")

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._session_factory()
        try:
            yield session
        finally:
            session.close()

    def ping(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:
            # Readiness converts database faults into HTTP 503. Detailed exceptions remain in logs.
            return False

    def status(self) -> StorageStatus:
        with self.engine.connect() as connection:
            journal_mode = str(connection.exec_driver_sql("PRAGMA journal_mode").scalar_one())
            foreign_keys = bool(connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one())
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()

        return StorageStatus(
            ready=True,
            database_path=str(self.database_path),
            journal_mode=journal_mode.lower(),
            foreign_keys=foreign_keys,
            migration_revision=str(revision) if revision is not None else None,
        )

    def close(self) -> None:
        self.engine.dispose()
