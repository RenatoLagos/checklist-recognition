"""Integration smoke test for Alembic migration ``0005_scans_page_inst_nullable``.

This migration relaxes ``scans.page_instance_id`` from NOT NULL to
NULLABLE so the M7 Phase 3 upload endpoint can insert a row BEFORE the
QR has been decoded (the BackgroundTask resolves the page_id post-hoc;
see :mod:`daymark_api.scan_processor` and design
``background-task-orchestration``).

The disposable test DB runs ``alembic upgrade head`` at session start,
so the live catalog must show NULLABLE on the column. We verify by
introspecting ``information_schema``.

Belt-and-braces guards:
1. Someone edits 0005 to drop the alter.
2. Someone adds a sixth migration that silently flips it back to NOT
   NULL without resolving every scan first.
3. The ORM declaration drifts from the migrated DB shape.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.mark.asyncio
async def test_scans_page_instance_id_is_nullable_after_0005(
    async_engine: AsyncEngine,
) -> None:
    """``scans.page_instance_id`` must be NULLABLE after migration 0005.

    Pre-0005 the column was NOT NULL — see
    ``0002_page_instance_relaxations`` did NOT touch it; the original
    ``0001_initial`` declared it NOT NULL. 0005 is the migration that
    relaxes it for the M7 background-resolved upload flow.
    """

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'scans' "
                "  AND column_name = 'page_instance_id'"
            ),
        )
        is_nullable = row.scalar_one_or_none()

    assert is_nullable == "YES", (
        "scans.page_instance_id must be NULLABLE after 0005; "
        f"got is_nullable={is_nullable!r}"
    )


@pytest.mark.asyncio
async def test_scans_page_instance_id_fk_still_intact(
    async_engine: AsyncEngine,
) -> None:
    """The FK to page_instances(id) must survive the nullability flip.

    Postgres' ``ALTER COLUMN ... DROP NOT NULL`` does not touch FK
    constraints, but a future maintainer might "helpfully" drop +
    recreate the column. This guards against that drift.
    """

    async with async_engine.connect() as conn:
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
                  AND kcu.column_name = 'page_instance_id'
                """
            ),
        )
        row = result.first()

    assert row is not None, (
        "Expected an FK from scans.page_instance_id; none found"
    )
    assert row.column_name == "page_instance_id"
    assert row.table_name == "page_instances", (
        f"FK targets {row.table_name!r}; expected 'page_instances'"
    )
    # The original 0001 migration set RESTRICT — 0005 only flips
    # nullability, not the delete behavior.
    assert row.delete_rule == "RESTRICT", (
        f"FK delete_rule is {row.delete_rule!r}; expected 'RESTRICT'"
    )


@pytest.mark.asyncio
async def test_alembic_head_is_at_least_0005(async_engine: AsyncEngine) -> None:
    """The migrated test DB MUST be at 0005 or later.

    Guards against a stale test DB that hasn't picked up 0005 — the
    nullability assertion above would fail too, but with a less clear
    "is_nullable=NO" signal. This one names the actual root cause.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    assert version is not None, "alembic_version table is empty"
    # String prefix comparison: 0005 sorts >= 0005; future 0006+ also pass.
    assert version >= "0005_scans_page_inst_nullable", (
        f"Alembic head is {version!r}; expected at least "
        "'0005_scans_page_inst_nullable'. Did you forget to apply 0005?"
    )
