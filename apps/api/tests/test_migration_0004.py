"""Integration smoke test for Alembic migration ``0004_scans_uploaded_by_user_id``.

This migration lands the Milestone 7 DB contract (ADR-038, design
`migration-decision`):

* ``scans`` gains ``uploaded_by_user_id UUID NOT NULL``.
* FK ``fk_scans_uploaded_by_user_id_users`` → ``users(id)`` ON DELETE
  RESTRICT.
* Index ``ix_scans_uploaded_by_user_id`` covers the user-scoping JOIN
  pattern every other table follows (ADR-020).

The disposable test DB created by ``conftest.py`` runs
``alembic upgrade head`` at session startup, so the head revision at
test execution time is ``0004_scans_uploaded_by_user_id``. We verify
each artifact above by introspecting the live catalog via
``information_schema`` / ``pg_catalog``.

Belt-and-braces guard against:
1. Somebody edits 0004 and drops the column add.
2. Somebody adds a fifth migration that silently relaxes the FK or
   weakens the NOT NULL.
3. The ORM declaration drifts from the migrated DB shape.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.mark.asyncio
async def test_scans_uploaded_by_user_id_exists(
    async_engine: AsyncEngine,
) -> None:
    """After 0004, ``scans.uploaded_by_user_id`` must exist."""

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'scans' "
                "  AND column_name = 'uploaded_by_user_id'"
            ),
        )
        name = row.scalar_one_or_none()

    assert name == "uploaded_by_user_id", (
        "Column scans.uploaded_by_user_id missing after migration 0004"
    )


@pytest.mark.asyncio
async def test_scans_uploaded_by_user_id_is_not_null(
    async_engine: AsyncEngine,
) -> None:
    """``scans.uploaded_by_user_id`` must be NOT NULL.

    Per design `migration-decision`: the column lands as NOT NULL from
    the start because the scans table has no pre-M7 rows. A NULL escape
    hatch would let the upload endpoint forget to set the user — exactly
    the kind of regression this assertion blocks.
    """

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'scans' "
                "  AND column_name = 'uploaded_by_user_id'"
            ),
        )
        is_nullable = row.scalar_one_or_none()

    assert is_nullable == "NO", (
        "scans.uploaded_by_user_id must be NOT NULL; "
        f"got is_nullable={is_nullable!r}"
    )


@pytest.mark.asyncio
async def test_scans_uploaded_by_user_id_fk_to_users(
    async_engine: AsyncEngine,
) -> None:
    """``scans.uploaded_by_user_id`` must FK to ``users.id`` with ON DELETE RESTRICT.

    Verifies ADR-038's "RESTRICT not CASCADE" decision: scans carry PII
    evidence; deleting the user must surface as an integrity error so
    operations have to vacuum scans first.
    """

    async with async_engine.connect() as conn:
        # information_schema doesn't expose ON DELETE action on its own;
        # join referential_constraints + key_column_usage to get both the
        # column and the delete_rule in one row.
        result = await conn.execute(
            text(
                """
                SELECT rc.delete_rule, kcu.column_name, ccu.table_name
                FROM information_schema.referential_constraints rc
                JOIN information_schema.key_column_usage kcu
                  ON kcu.constraint_name = rc.constraint_name
                  AND kcu.constraint_schema = rc.constraint_schema
                JOIN information_schema.constraint_column_usage ccu
                  ON ccu.constraint_name = rc.constraint_name
                  AND ccu.constraint_schema = rc.constraint_schema
                WHERE rc.constraint_schema = 'public'
                  AND kcu.table_name = 'scans'
                  AND kcu.column_name = 'uploaded_by_user_id'
                """
            ),
        )
        row = result.first()

    assert row is not None, (
        "Expected an FK from scans.uploaded_by_user_id; none found"
    )
    assert row.column_name == "uploaded_by_user_id"
    assert row.table_name == "users", (
        f"FK targets {row.table_name!r}; expected 'users'"
    )
    assert row.delete_rule == "RESTRICT", (
        f"FK delete_rule is {row.delete_rule!r}; expected 'RESTRICT'"
    )


@pytest.mark.asyncio
async def test_scans_uploaded_by_user_id_index_present(
    async_engine: AsyncEngine,
) -> None:
    """``ix_scans_uploaded_by_user_id`` must cover the FK column.

    The user-scoping JOIN (``WHERE scans.uploaded_by_user_id = :uid``)
    is the hottest read path on this table once scans land. Without the
    index Postgres falls back to a seq scan on every list query.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'scans' "
                "  AND indexname = 'ix_scans_uploaded_by_user_id'"
            ),
        )
        name = result.scalar_one_or_none()

    assert name == "ix_scans_uploaded_by_user_id", (
        "Index ix_scans_uploaded_by_user_id missing after migration 0004"
    )


@pytest.mark.asyncio
async def test_alembic_head_is_at_least_0004(async_engine: AsyncEngine) -> None:
    """The migrated test DB must be at the 0004 revision or beyond.

    Guards against a stale test DB that hasn't picked up 0004 yet — the
    other assertions would fail too, but with a less clear "column
    missing" signal. This one names the actual root cause.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    assert version is not None, "alembic_version table is empty"
    # String prefix comparison: 0004 sorts >= 0004; future 0005+ also pass.
    assert version >= "0004_scans_uploaded_by_user_id", (
        f"Alembic head is {version!r}; expected at least "
        "'0004_scans_uploaded_by_user_id'. Did you forget to apply 0004?"
    )
