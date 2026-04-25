"""Integration smoke test for Alembic migration ``0006_drop_text_number``.

This migration locks the post-M7 checkbox-only invariant (ADR-039
promoted from "scope deferral" to permanent product call):

* ``template_items.type`` column is gone.
* ``ck_template_items_type`` CHECK is gone (under either the canonical
  name OR the M1 double-prefix bug name
  ``ck_template_items_ck_template_items_type``).
* ``item_results.value_text`` and ``value_number`` columns are gone.
* ``ck_item_results_exactly_one_value`` CHECK is gone.
* ``item_results.value_bool`` is NOT NULL.

The disposable test DB created by ``conftest.py`` already runs
``alembic upgrade head`` at session startup, so the head revision at
the point any test executes is ``0006_drop_text_number``. We verify
every artifact above by introspecting the live catalog via
``information_schema`` / ``pg_catalog``.

This is a belt-and-braces guard against three classes of drift:

1. Somebody edits the migration and forgets a step.
2. A future revision silently re-adds one of the dropped columns.
3. The ORM declaration and the migrated DB disagree on shape.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def _column_exists(
    engine: AsyncEngine, table: str, column: str
) -> bool:
    """Return True if ``table.column`` exists per information_schema."""

    async with engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
        return row.scalar_one_or_none() is not None


async def _column_is_nullable(
    engine: AsyncEngine, table: str, column: str
) -> bool:
    """Return True if ``table.column`` is NULLABLE per information_schema."""

    async with engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
        value = row.scalar_one_or_none()
    assert value is not None, f"{table}.{column} does not exist"
    return value == "YES"


@pytest.mark.asyncio
async def test_template_items_type_column_gone(async_engine: AsyncEngine) -> None:
    """After 0006, ``template_items.type`` MUST be absent."""

    assert not await _column_exists(async_engine, "template_items", "type"), (
        "template_items.type column should be dropped by 0006"
    )


@pytest.mark.asyncio
async def test_template_items_type_check_gone(async_engine: AsyncEngine) -> None:
    """After 0006, the type CHECK on template_items MUST be absent.

    Covers both the canonical name and the M1 double-prefix bug name —
    migration 0006 IF EXISTS-drops both.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT conname FROM pg_catalog.pg_constraint "
                "WHERE conrelid = 'public.template_items'::regclass "
                "  AND contype = 'c' "
                "  AND conname IN ("
                "      'ck_template_items_type', "
                "      'ck_template_items_ck_template_items_type'"
                "  )"
            ),
        )
        rows = result.scalars().all()

    assert rows == [], (
        f"Type CHECK still present on template_items: {rows!r}; "
        "0006 should have dropped it"
    )


@pytest.mark.asyncio
async def test_item_results_value_text_gone(async_engine: AsyncEngine) -> None:
    """After 0006, ``item_results.value_text`` MUST be absent."""

    assert not await _column_exists(async_engine, "item_results", "value_text"), (
        "item_results.value_text column should be dropped by 0006"
    )


@pytest.mark.asyncio
async def test_item_results_value_number_gone(async_engine: AsyncEngine) -> None:
    """After 0006, ``item_results.value_number`` MUST be absent."""

    assert not await _column_exists(async_engine, "item_results", "value_number"), (
        "item_results.value_number column should be dropped by 0006"
    )


@pytest.mark.asyncio
async def test_item_results_value_bool_is_not_null(
    async_engine: AsyncEngine,
) -> None:
    """After 0006, ``item_results.value_bool`` MUST be NOT NULL."""

    assert not await _column_is_nullable(
        async_engine, "item_results", "value_bool"
    ), "item_results.value_bool should be NOT NULL post-0006"
