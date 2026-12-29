from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import URL, Engine, create_engine, event

SQLITE_BUSY_TIMEOUT_MS = 5_000


def sqlite_url(database_path: Path) -> URL:
    """Build a platform-safe SQLite URL without hand-concatenating Windows drive paths."""

    return URL.create("sqlite+pysqlite", database=str(database_path))


def create_sqlite_engine(database_path: Path) -> Engine:
    """Create the local business database engine and enforce desktop-safe SQLite pragmas.

    ``check_same_thread=False`` is intentional: FastAPI may execute synchronous dependencies and
    route functions on worker threads. SQLAlchemy still owns connection checkout/return semantics.
    """

    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        sqlite_url(database_path),
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
        pool_size=8,
        max_overflow=0,
        pool_timeout=1.0,
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection: sqlite3.Connection, _: object) -> None:
        cursor = dbapi_connection.cursor()
        try:
            # Foreign keys are disabled by SQLite unless enabled per connection.
            cursor.execute("PRAGMA foreign_keys = ON")
            # WAL allows readers to continue while the single local writer commits.
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA synchronous = NORMAL")
            cursor.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        finally:
            cursor.close()

    return engine
