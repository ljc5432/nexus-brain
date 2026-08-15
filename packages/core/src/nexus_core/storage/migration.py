from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine


def migration_directory() -> Path:
    return Path(__file__).with_name("migrations")


def run_migrations(engine: Engine) -> None:
    """Upgrade the business database to the repository's current schema.

    We pass an existing SQLAlchemy connection into Alembic instead of rebuilding a database URL.
    Besides avoiding Windows path edge cases, this guarantees migrations use the exact same engine
    configuration as normal application access.
    """

    config = Config()
    config.set_main_option("script_location", str(migration_directory()))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
