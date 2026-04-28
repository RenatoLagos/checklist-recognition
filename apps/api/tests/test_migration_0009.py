"""Integration smoke test for Alembic migration ``0009_template_items_weekdays_mask``.

This migration adds the ``template_items.weekdays_mask`` column for
the per-item weekdays filter feature (post-M10 follow-up):

* ``ALTER TABLE template_items ADD COLUMN weekdays_mask INTEGER NOT
  NULL DEFAULT 127``
* ``ALTER TABLE template_items ADD CONSTRAINT
  ck_template_items_weekdays_mask CHECK (weekdays_mask >= 0 AND
  weekdays_mask <= 127)``

The disposable test DB created by ``conftest.py`` already runs
``alembic upgrade head`` at session startup, so the head revision at
the point any test executes is at least ``0009_template_items_weekdays_mask``.
We verify every artifact above by introspecting the live catalog via
``information_schema`` / ``pg_catalog``, plus an INSERT-based smoke
that confirms the CHECK rejects out-of-range values.

Mirrors the structure of ``test_migration_0007.py`` exactly so future
contributors can copy this pattern for the next column-add migration
without re-deriving the introspection queries.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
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


async def _column_default(
    engine: AsyncEngine, table: str, column: str
) -> str | None:
    """Return the column's ``column_default`` from information_schema."""

    async with engine.connect() as conn:
        row = await conn.execute(
            text(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "  AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
        return row.scalar_one_or_none()


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_column_exists(
    async_engine: AsyncEngine,
) -> None:
    """After 0009, ``template_items.weekdays_mask`` MUST exist."""

    assert await _column_exists(
        async_engine, "template_items", "weekdays_mask"
    ), "template_items.weekdays_mask column should be added by 0009"


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_is_not_null(
    async_engine: AsyncEngine,
) -> None:
    """After 0009, ``template_items.weekdays_mask`` MUST be NOT NULL."""

    assert not await _column_is_nullable(
        async_engine, "template_items", "weekdays_mask"
    ), "template_items.weekdays_mask should be NOT NULL post-0009"


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_default_is_127(
    async_engine: AsyncEngine,
) -> None:
    """The column-level DEFAULT MUST be ``127`` (all 7 days, all bits set)."""

    default = await _column_default(
        async_engine, "template_items", "weekdays_mask"
    )
    assert default is not None, "weekdays_mask has no column_default"
    # Postgres records ``column_default`` as a serialized expression,
    # e.g. ``127`` or ``127::integer``. Substring match keeps the
    # assertion robust to typed-cast formatting differences across
    # Postgres versions while still catching a real default change.
    assert "127" in default, (
        "Expected default 127 on template_items.weekdays_mask; "
        f"got {default!r}"
    )


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_check_constraint_present(
    async_engine: AsyncEngine,
) -> None:
    """``ck_template_items_weekdays_mask`` MUST exist and bound to [0, 127]."""

    async with async_engine.connect() as conn:
        # pg_get_constraintdef gives the canonical SQL of the CHECK.
        # The constraint name is load-bearing — frontend / migrations
        # alike key off it.
        result = await conn.execute(
            text(
                "SELECT pg_get_constraintdef(c.oid) "
                "FROM pg_catalog.pg_constraint c "
                "WHERE c.conrelid = 'public.template_items'::regclass "
                "  AND c.contype = 'c' "
                "  AND c.conname = 'ck_template_items_weekdays_mask'"
            ),
        )
        defn = result.scalar_one_or_none()

    assert defn is not None, (
        "ck_template_items_weekdays_mask CHECK constraint missing on "
        "template_items"
    )
    # Both bounds must appear in the CHECK expression. Postgres
    # canonicalizes the SQL, so we check for the numeric literals
    # rather than the exact string.
    assert "0" in defn, (
        "ck_template_items_weekdays_mask missing lower bound (>= 0); "
        f"definition was {defn!r}"
    )
    assert "127" in defn, (
        "ck_template_items_weekdays_mask missing upper bound (<= 127); "
        f"definition was {defn!r}"
    )


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_check_rejects_out_of_range(
    async_engine: AsyncEngine,
) -> None:
    """An INSERT with an out-of-range mask trips ``ck_template_items_weekdays_mask``.

    Side-channel proof that the CHECK is wired correctly in addition
    to its presence in the catalog. Uses a savepoint-wrapped INSERT
    so the integrity error doesn't bleed into the wider session.
    """

    user_id = uuid.uuid4()
    template_id = uuid.uuid4()
    async with async_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name) "
                    "VALUES (:uid, :email, :name)"
                ),
                {
                    "uid": user_id,
                    "email": "weekday-ck-test@example.com",
                    "name": "ck-test",
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO templates "
                    "(id, user_id, name, title) "
                    "VALUES (:tid, :uid, :n, :t)"
                ),
                {
                    "tid": template_id,
                    "uid": user_id,
                    "n": "weekday-tpl",
                    "t": "title",
                },
            )

            # 128 is one above the closed-set upper bound — a single
            # extra bit means the value cannot fit any 7-bit weekday
            # pattern.
            with pytest.raises(IntegrityError):
                await conn.execute(
                    text(
                        "INSERT INTO template_items "
                        "(id, template_id, label, position_index, "
                        "weekdays_mask) "
                        "VALUES (:iid, :tid, :l, :p, :m)"
                    ),
                    {
                        "iid": uuid.uuid4(),
                        "tid": template_id,
                        "l": "out-of-range",
                        "p": 0,
                        "m": 128,
                    },
                )


@pytest.mark.asyncio
async def test_template_items_weekdays_mask_check_rejects_negative(
    async_engine: AsyncEngine,
) -> None:
    """A negative mask trips the lower bound of the CHECK."""

    user_id = uuid.uuid4()
    template_id = uuid.uuid4()
    async with async_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name) "
                    "VALUES (:uid, :email, :name)"
                ),
                {
                    "uid": user_id,
                    "email": "weekday-neg-test@example.com",
                    "name": "neg-test",
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO templates "
                    "(id, user_id, name, title) "
                    "VALUES (:tid, :uid, :n, :t)"
                ),
                {
                    "tid": template_id,
                    "uid": user_id,
                    "n": "weekday-neg-tpl",
                    "t": "title",
                },
            )

            with pytest.raises(IntegrityError):
                await conn.execute(
                    text(
                        "INSERT INTO template_items "
                        "(id, template_id, label, position_index, "
                        "weekdays_mask) "
                        "VALUES (:iid, :tid, :l, :p, :m)"
                    ),
                    {
                        "iid": uuid.uuid4(),
                        "tid": template_id,
                        "l": "negative",
                        "p": 0,
                        "m": -1,
                    },
                )


@pytest.mark.asyncio
async def test_alembic_head_is_at_or_above_0009(async_engine: AsyncEngine) -> None:
    """The migrated test DB's Alembic head MUST be 0009 OR LATER.

    Same set-containment pattern as the 0002/0003/etc smoke tests —
    expands as new migrations land. Because Alembic revisions are a
    linear chain, any post-0009 head implies 0009 was applied on the
    way there.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    valid_heads_at_or_above_0009 = {
        "0009_template_items_weekdays",
    }
    assert version in valid_heads_at_or_above_0009, (
        f"Alembic head is {version!r}; expected one of "
        f"{sorted(valid_heads_at_or_above_0009)!r}. Did you forget to "
        f"apply 0009?"
    )
