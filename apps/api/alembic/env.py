"""Alembic migration environment — async variant for SQLAlchemy 2.

Two things make this file different from the default Alembic template:

1. It pulls the database URL from :func:`daymark_api.core.config.get_settings`
   rather than ``config.get_main_option("sqlalchemy.url")``. The DSN lives
   in exactly one place (the environment), so ``alembic upgrade`` in CI
   and integration tests reads the same URL the running API does.

2. It imports :mod:`daymark_api.models` purely for its side effect of
   registering every ORM class on ``Base.metadata``. Without this import
   ``target_metadata`` would be empty and autogenerate would silently
   propose dropping every table — a classic async-Alembic footgun.

Online mode uses :class:`~sqlalchemy.ext.asyncio.AsyncEngine` with
``NullPool`` — migrations are short-lived, we don't need a warm pool,
and avoiding the pool eliminates a class of "connection already in use"
surprises when Alembic's internal runner interleaves operations.
Offline mode (``alembic upgrade --sql``) falls back to the classic
synchronous path because it only emits SQL to stdout and never talks to
the database.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Import the models package so every ORM class registers onto
# Base.metadata BEFORE we hand it to Alembic as target_metadata.
# This is a side-effect import — do not remove even if "unused".
from daymark_api import models  # noqa: F401
from daymark_api.core.base import Base
from daymark_api.core.config import get_settings

# Alembic's Config holds the .ini settings; we only use it for logging setup
# and to read non-URL options. The DSN itself comes from Settings (see below).
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Pass every model's metadata to Alembic. Import daymark_api.models above
# has populated it; autogenerate will now see all eight tables.
target_metadata = Base.metadata


def _resolve_database_url() -> str:
    """Return the DSN Alembic should migrate against.

    Pulled from Settings so there is a single source of truth. If a test
    harness explicitly sets ``sqlalchemy.url`` on the Alembic config
    (via ``-x url=...`` or ``config.set_main_option``), that wins — this
    is the hook the disposable-DB integration fixture (ADR-008) uses.
    """

    override = config.get_main_option("sqlalchemy.url")
    if override:
        return override
    return get_settings().database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode — emit SQL, never connect.

    Used by ``alembic upgrade --sql`` to generate a migration script for
    a DBA to apply manually. Matches the Alembic stock template.
    """

    url = _resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations against a live connection.

    Called inside the async runner via ``run_sync`` because Alembic's
    migration operations are still synchronous internally. ``compare_type=True``
    makes autogenerate detect column type changes, which we care about
    (e.g. ``Numeric`` vs ``Numeric(10, 2)``).
    """

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online_async() -> None:
    """Create an async engine and run migrations against it.

    ``NullPool`` because Alembic only needs one short-lived connection;
    a pooled engine would produce leftover idle connections that the
    test harness then has to clean up.
    """

    connectable: AsyncEngine = create_async_engine(
        _resolve_database_url(),
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Synchronous entry point that drives the async runner."""

    asyncio.run(run_migrations_online_async())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
