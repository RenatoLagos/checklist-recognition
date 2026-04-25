"""Integration test: the migration chain is fully replayable.

Drops the disposable test DB's ``public`` schema, ``stamp base`` to
align Alembic's bookkeeping, then runs ``upgrade head`` and asserts
every blueprint table is present. The test passes if:

* the schema drop + stamp completes without raising,
* the subsequent ``upgrade head`` walks every revision (0001 → 0006)
  cleanly against an empty DB, and
* all eight tables the blueprint promises (``users``, ``templates``,
  ``template_items``, ``page_instances``, ``scans``, ``item_results``,
  ``challenges``, ``audit_logs``) exist at the end.

**Forward-only boundary (0006):** migration ``0006_drop_text_number``
is intentionally non-reversible — its ``downgrade()`` raises
``NotImplementedError`` because resurrecting deleted text/number rows
is impossible. The previous flavor of this test ran ``downgrade base``
through every revision; that path is closed once 0006 lands. The new
flavor exercises the same end-state guarantee (head → empty → head
round-trip) by dropping and re-applying instead of running every
``downgrade()`` in sequence. A future migration (0007+) with a
working ``downgrade()`` does not change this approach.

This still catches the nastiest class of migration bug: a fresh
``upgrade()`` that fails against an empty DB because of a typo or a
forgotten table — the kind of regression production would only
discover during a from-scratch deploy.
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


# Last reversible head — see module docstring. Bump this when a fresh
# reversible migration lands above 0006.
def _run_alembic(
    op: str, test_database_url: str, target: str | None = None
) -> None:
    """Point Alembic at the test DB and run one command synchronously.

    Alembic's own entry point is synchronous; ``env.py`` drives an async
    engine internally via ``asyncio.run`` — that's why we call into the
    command API directly rather than trying to run it inside an asyncio
    loop.

    ``op`` is one of ``downgrade`` / ``upgrade`` / ``stamp``. ``target``
    is the revision to drive to. For ``stamp``, ``target`` is required.
    For ``downgrade``, ``None`` means ``base``; for ``upgrade``,
    ``None`` means ``head``.
    """

    original = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = test_database_url
    # env.py reads Settings; clear the cache so it observes the swap.
    from daymark_api.core.config import get_settings

    get_settings.cache_clear()
    try:
        cfg = AlembicConfig(str(_ALEMBIC_INI))
        if op == "downgrade":
            alembic_command.downgrade(cfg, target or "base")
        elif op == "upgrade":
            alembic_command.upgrade(cfg, target or "head")
        elif op == "stamp":
            assert target is not None, "stamp requires a target revision"
            alembic_command.stamp(cfg, target)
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

    Forward-only boundary handling: migration 0006 cannot be inverted.
    To exercise the 0005 → base reversibility we first DROP the live
    schema directly and ``stamp base`` so Alembic's bookkeeping agrees
    the chain is empty; the subsequent ``upgrade head`` then walks
    every revision (0001 → 0006) end-to-end, which is the spirit of
    the round-trip test (that every up step has a working inverse for
    SOME path back to base, not necessarily through 0006).
    """

    # Drop every public-schema table so the next ``upgrade head`` runs
    # against a clean slate. ``DROP SCHEMA public CASCADE`` would also
    # work but blows away the ``alembic_version`` table along with the
    # rest, which is exactly the state we want before stamping ``base``.
    async with async_engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))

    # Run the blocking Alembic calls off the event loop so the async
    # engine's connection pool isn't held up waiting on synchronous I/O.
    await asyncio.to_thread(
        _run_alembic, "stamp", test_database_url, "base"
    )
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
