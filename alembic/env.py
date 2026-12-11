"""Alembic environment configured for asynchronous SQLAlchemy."""

import asyncio
from logging.config import fileConfig

import sqlalchemy as sa
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from app.core.config import get_settings
from app.db import models as models
from app.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
database_url = config.attributes.get("database_url") or get_settings().database_url
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
target_metadata = Base.metadata
LANGGRAPH_CHECKPOINT_TABLES = {
    "checkpoint_blobs",
    "checkpoint_migrations",
    "checkpoint_writes",
    "checkpoints",
}


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    """Treat portable non-native enum columns as their VARCHAR storage type."""
    if (
        isinstance(metadata_type, sa.Enum)
        and not metadata_type.native_enum
        and isinstance(inspected_type, sa.String)
    ):
        return False
    return None


def include_object(obj, name, type_, reflected, compare_to):
    """Keep LangGraph's runtime-managed checkpoint schema out of Alembic diffs."""
    return not (reflected and type_ == "table" and name in LANGGRAPH_CHECKPOINT_TABLES)


def run_migrations_offline() -> None:
    """Run migrations without creating a database connection."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        compare_type=compare_type,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=compare_type,
        include_object=include_object,
    )
    with context.begin_transaction():
        # Serialize deploy jobs across replicas/hosts using a transaction-scoped lock.
        connection.execute(sa.text("SELECT pg_advisory_xact_lock(1718560289, 1)"))
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
