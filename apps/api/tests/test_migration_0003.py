"""Integration smoke test for Alembic migration ``0003_page_instance_rendered_at``.

This migration lands the Milestone 5 DB contract (ADR-025):

* ``page_instances`` gains ``rendered_at TIMESTAMPTZ NULL`` — the
  timestamp of the most recent successful render, NULL on rows that
  have never been rendered.

The disposable test DB created by ``conftest.py`` runs
``alembic upgrade head`` at session startup, so the head revision at
the point any test executes is ``0003_page_instance_rendered_at``.
We verify every artifact above by introspecting the live catalog via
``information_schema`` / ``pg_catalog``.

This is a belt-and-braces guard against three classes of drift:
1. Somebody edits the migration and drops the column add.
2. Somebody adds a fourth M5-era migration that silently rolls the
   column back to NOT NULL.
3. The ORM declaration and the migrated DB disagree on shape.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.mark.asyncio
async def test_page_instances_rendered_at_exists(
    async_engine: AsyncEngine,
) -> None:
    """After 0003, ``page_instances.rendered_at`` must exist."""

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'page_instances' "
                "  AND column_name = 'rendered_at'"
            ),
        )
        name = row.scalar_one_or_none()

    assert name == "rendered_at", (
        "Column page_instances.rendered_at missing after migration 0003"
    )


@pytest.mark.asyncio
async def test_page_instances_rendered_at_is_nullable(
    async_engine: AsyncEngine,
) -> None:
    """``page_instances.rendered_at`` must be NULLABLE.

    M4 creates page_instances rows BEFORE they are rendered (M5
    fills the column in). A non-nullable default would either force a
    sentinel value (ugly) or require a two-phase migration. Nullable is
    the canonical M5 shape per ADR-025.
    """

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'page_instances' "
                "  AND column_name = 'rendered_at'"
            ),
        )
        is_nullable = row.scalar_one_or_none()

    assert is_nullable == "YES", (
        f"page_instances.rendered_at must be NULLABLE; got is_nullable={is_nullable!r}"
    )


@pytest.mark.asyncio
async def test_page_instances_rendered_at_is_timestamptz(
    async_engine: AsyncEngine,
) -> None:
    """``page_instances.rendered_at`` must be ``TIMESTAMP WITH TIME ZONE``.

    The ORM declares ``DateTime(timezone=True)`` which Postgres renders
    as ``timestamp with time zone``. A mismatch here would silently strip
    offset info on write and surface as naive-datetime bugs in readers.
    """

    async with async_engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = 'page_instances' "
                "  AND column_name = 'rendered_at'"
            ),
        )
        data_type = row.scalar_one_or_none()

    assert data_type == "timestamp with time zone", (
        f"page_instances.rendered_at must be TIMESTAMPTZ; got {data_type!r}"
    )


@pytest.mark.asyncio
async def test_alembic_head_is_at_least_0003(async_engine: AsyncEngine) -> None:
    """The migrated test DB's Alembic head MUST be 0003 OR LATER.

    Guards against someone forgetting to rerun migrations after adding
    0003 — if the test DB is still at 0002 the other assertions here
    would fail, but the specific error would be confusing. This one
    fails with a clear "head is X, expected 0003-or-later" message.

    The set expands as new migrations land (M7 added 0004). Because
    Alembic revisions are a linear chain in this project, any
    post-0003 head implies 0003 was applied on the way there.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    valid_heads_at_or_above_0003 = {
        "0003_page_instance_rendered_at",
        "0004_scans_uploaded_by_user_id",
        "0005_scans_page_inst_nullable",
        "0006_drop_text_number",
        "0007_template_pdf_variant",
        "0008_user_profile_fields",
        "0009_template_items_weekdays",
    }
    assert version in valid_heads_at_or_above_0003, (
        f"Alembic head is {version!r}; expected one of "
        f"{sorted(valid_heads_at_or_above_0003)!r}. Did you forget to apply 0003+?"
    )
