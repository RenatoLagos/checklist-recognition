"""Integration test: the initial migration is reversible.

Runs the full ``downgrade base`` -> ``upgrade head`` round-trip against
the disposable test DB created by ``conftest.py``. The test passes if:

* the downgrade completes without raising (every ``op.create_*`` in the
  migration has a matching teardown in ``downgrade()``),
* a subsequent ``upgrade head`` completes cleanly, and
* all eight tables the blueprint promises (``users``, ``templates``,
  ``template_items``, ``page_instances``, ``scans``, ``item_results``,
  ``challenges``, ``audit_logs``) exist after the second upgrade.

This catches the single nastiest class of migration bug early: a
``downgrade()`` that silently misses a column, trigger, or enum and
leaves the DB in a broken state that production would only discover
during an actual rollback.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
_EXPECTED_TABLES = {
    "users",
    "templates",
    "template_items",
    "page_instances",
    "scans",
    "item_results",
    "challenges",
    "audit_logs",
}


def _run_alembic(op: str, test_database_url: str) -> None:
    """Point Alembic at the test DB and run one command synchronously.

    Alembic's own entry point is synchronous; ``env.py`` drives an async
    engine internally via ``asyncio.run`` — that's why we call into the
    command API directly rather than trying to run it inside an asyncio
    loop.
    """

    original = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = test_database_url
    # env.py reads Settings; clear the cache so it observes the swap.
    from daymark_api.core.config import get_settings

    get_settings.cache_clear()
    try:
        cfg = AlembicConfig(str(_ALEMBIC_INI))
        if op == "downgrade":
            alembic_command.downgrade(cfg, "base")
        elif op == "upgrade":
            alembic_command.upgrade(cfg, "head")
        else:  # pragma: no cover — defensive
            raise ValueError(f"Unsupported alembic op: {op!r}")
    finally:
        os.environ["DATABASE_URL"] = original
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_migration_round_trip_recreates_all_tables(
    async_engine: AsyncEngine,
    test_database_url: str,
) -> None:
    """Downgrade to base, upgrade to head, verify all 8 tables exist.

    Notes:

    * We dispose the test engine briefly during the Alembic downgrade so
      the migration's own connection isn't competing with pooled ones.
    * After the round-trip we query ``pg_catalog.pg_tables`` rather than
      SQLAlchemy's ``Inspector`` because the latter caches schema data
      on the engine and wouldn't see the fresh set of tables without a
      manual invalidation.
    """

    # Run the blocking Alembic calls off the event loop so the async
    # engine's connection pool isn't held up waiting on synchronous I/O.
    await asyncio.to_thread(_run_alembic, "downgrade", test_database_url)
    await asyncio.to_thread(_run_alembic, "upgrade", test_database_url)

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT tablename FROM pg_catalog.pg_tables "
                "WHERE schemaname = 'public'",
            ),
        )
        actual_tables = {row[0] for row in result.all()}

    missing = _EXPECTED_TABLES - actual_tables
    assert not missing, f"Missing tables after round-trip upgrade: {missing}"
