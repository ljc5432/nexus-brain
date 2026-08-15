from __future__ import annotations

from alembic import context
from sqlalchemy import Connection, engine_from_config, pool

from nexus_core.storage.models import Base

config = context.config
target_metadata = Base.metadata


def configure_context(connection: Connection) -> None:
    # render_as_batch keeps future SQLite ALTER migrations predictable without forcing S2 to use
    # hand-written table-copy SQL.
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_as_batch=True,
    )


external_connection = config.attributes.get("connection")
if external_connection is not None:
    configure_context(external_connection)
    with context.begin_transaction():
        context.run_migrations()
else:
    # CLI fallback for developers running Alembic manually. The application normally injects the
    # connection programmatically from StorageRuntime.
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        configure_context(connection)
        with context.begin_transaction():
            context.run_migrations()
