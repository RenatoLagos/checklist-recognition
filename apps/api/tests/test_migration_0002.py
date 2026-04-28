"""Integration smoke test for Alembic migration ``0002_page_instance_relaxations``.

This migration lands the Milestone 4 DB contract (ADR-021):

* ``page_instances.pdf_file_path`` becomes NULLABLE.
* ``page_instances.qr_payload`` becomes NULLABLE.
* ``page_instances`` gains ``UNIQUE (challenge_id, challenge_day)``
  (``uq_page_instances_challenge_day``).
* ``item_results.page_instance_id`` FK flips to ``ON DELETE CASCADE``.
* ``item_results`` gains ``ck_item_results_exactly_one_value`` — exactly
  one of ``(value_bool, value_text, value_number)`` is non-NULL.

The disposable test DB created by ``conftest.py`` already runs
``alembic upgrade head`` at session startup, so the head revision at the
point any test executes is ``0002_page_instance_relaxations``. We verify
every artifact above is present by introspecting the live catalog via
``information_schema`` / ``pg_catalog``.

This is a belt-and-braces guard against three classes of drift:
1. Somebody edits the migration and forgets a column.
2. Somebody adds a third M4-era migration that silently undoes 0002's
   nullability flip or FK change.
3. The ORM declaration and the migrated DB disagree on shape.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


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
async def test_page_instances_pdf_file_path_is_nullable(
    async_engine: AsyncEngine,
) -> None:
    """After 0002, ``page_instances.pdf_file_path`` must accept NULL."""

    assert await _column_is_nullable(async_engine, "page_instances", "pdf_file_path")


@pytest.mark.asyncio
async def test_page_instances_qr_payload_is_nullable(
    async_engine: AsyncEngine,
) -> None:
    """After 0002, ``page_instances.qr_payload`` must accept NULL."""

    assert await _column_is_nullable(async_engine, "page_instances", "qr_payload")


@pytest.mark.asyncio
async def test_unique_constraint_challenge_day_present(
    async_engine: AsyncEngine,
) -> None:
    """``uq_page_instances_challenge_day`` must guard (challenge_id, challenge_day)."""

    async with async_engine.connect() as conn:
        # information_schema.table_constraints gives us the UNIQUE name;
        # key_column_usage gives us the covered columns.
        result = await conn.execute(
            text(
                "SELECT kcu.column_name, kcu.ordinal_position "
                "FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu "
                "  ON tc.constraint_name = kcu.constraint_name "
                " AND tc.table_schema = kcu.table_schema "
                "WHERE tc.table_schema = 'public' "
                "  AND tc.table_name = 'page_instances' "
                "  AND tc.constraint_type = 'UNIQUE' "
                "  AND tc.constraint_name = 'uq_page_instances_challenge_day' "
                "ORDER BY kcu.ordinal_position"
            ),
        )
        rows = result.all()

    columns = [r[0] for r in rows]
    assert columns == ["challenge_id", "challenge_day"], (
        f"Expected uq_page_instances_challenge_day on (challenge_id, "
        f"challenge_day); got {columns!r}"
    )


@pytest.mark.asyncio
async def test_item_results_page_instance_fk_is_cascade(
    async_engine: AsyncEngine,
) -> None:
    """FK ``item_results.page_instance_id`` -> ``page_instances.id`` must CASCADE on delete."""

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT rc.delete_rule "
                "FROM information_schema.referential_constraints rc "
                "JOIN information_schema.table_constraints tc "
                "  ON rc.constraint_name = tc.constraint_name "
                " AND rc.constraint_schema = tc.table_schema "
                "WHERE tc.table_schema = 'public' "
                "  AND tc.table_name = 'item_results' "
                "  AND tc.constraint_name = "
                "      'fk_item_results_page_instance_id_page_instances'"
            ),
        )
        delete_rule = result.scalar_one_or_none()

    assert delete_rule == "CASCADE", (
        f"Expected ON DELETE CASCADE on item_results.page_instance_id FK; "
        f"got {delete_rule!r}"
    )


@pytest.mark.asyncio
async def test_item_results_exactly_one_value_check_state(
    async_engine: AsyncEngine,
) -> None:
    """The exactly-one-value CHECK state matches the migration head.

    M4 (0002) created ``ck_item_results_exactly_one_value`` to enforce
    the polymorphic exactly-one-of contract on
    ``(value_bool, value_text, value_number)``. The post-M7 polish
    (migration 0006, ADR-039 promoted) drops it because the table no
    longer has the polymorphic columns to constrain.

    The assertion therefore depends on the alembic head:

    * ``< 0006_drop_text_number`` — CHECK MUST exist.
    * ``>= 0006_drop_text_number`` — CHECK MUST be gone.
    """

    async with async_engine.connect() as conn:
        head_result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        head = head_result.scalar_one_or_none()

        ck_result = await conn.execute(
            text(
                "SELECT conname FROM pg_catalog.pg_constraint "
                "WHERE conrelid = 'public.item_results'::regclass "
                "  AND contype = 'c' "
                "  AND conname = 'ck_item_results_exactly_one_value'"
            ),
        )
        present = ck_result.scalar_one_or_none() is not None

    # Sort comparison via the leading numeric prefix is robust enough
    # for the linear migration chain; revisions are zero-padded so
    # string ordering matches numeric ordering.
    if head is not None and head >= "0006":
        assert not present, (
            "ck_item_results_exactly_one_value should be GONE post-0006 "
            "(migration 0006 dropped it for the checkbox-only invariant)"
        )
    else:
        assert present, (
            "ck_item_results_exactly_one_value missing on item_results "
            f"(head={head!r}; expected the CHECK pre-0006)"
        )


@pytest.mark.asyncio
async def test_alembic_head_is_at_or_above_0002(async_engine: AsyncEngine) -> None:
    """The migrated test DB's Alembic head MUST be 0002 OR LATER.

    Guards against someone forgetting to rerun migrations after adding
    0002 — if the test DB is still at 0001 the other assertions here
    would fail, but the specific error would be confusing. This one
    fails with a clear "head is X, expected 0002-or-later" message.

    The set expands as new migrations land. Because Alembic revisions
    are a linear chain in this project, any post-0002 head implies
    0002 was applied on the way there (0003 depends on 0002, etc.).
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    valid_heads_at_or_above_0002 = {
        "0002_page_instance_relaxations",
        "0003_page_instance_rendered_at",
        "0004_scans_uploaded_by_user_id",
        "0005_scans_page_inst_nullable",
        "0006_drop_text_number",
        "0007_template_pdf_variant",
        "0008_user_profile_fields",
        "0009_template_items_weekdays",
    }
    assert version in valid_heads_at_or_above_0002, (
        f"Alembic head is {version!r}; expected one of "
        f"{sorted(valid_heads_at_or_above_0002)!r}. Did you forget to apply 0002+?"
    )
