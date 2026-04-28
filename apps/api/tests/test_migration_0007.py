"""Integration smoke test for Alembic migration ``0007_template_pdf_variant``.

This migration adds the ``templates.pdf_variant`` column for the 3 PDF
variants feature (Phase 4):

* ``ALTER TABLE templates ADD COLUMN pdf_variant VARCHAR(20) NOT NULL
  DEFAULT 'default'``
* ``ALTER TABLE templates ADD CONSTRAINT ck_templates_pdf_variant
  CHECK (pdf_variant IN ('default', 'corporate', 'elegant'))``

The disposable test DB created by ``conftest.py`` already runs
``alembic upgrade head`` at session startup, so the head revision at
the point any test executes is ``0007_template_pdf_variant``. We
verify every artifact above by introspecting the live catalog via
``information_schema`` / ``pg_catalog``, plus an INSERT-based smoke
that confirms the CHECK rejects unknown values.

This is a belt-and-braces guard against three classes of drift:

1. Somebody edits the migration and forgets a step.
2. A future revision silently relaxes the CHECK constraint.
3. The ORM declaration and the migrated DB disagree on shape.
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
async def test_templates_pdf_variant_column_exists(async_engine: AsyncEngine) -> None:
    """After 0007, ``templates.pdf_variant`` MUST exist."""

    assert await _column_exists(async_engine, "templates", "pdf_variant"), (
        "templates.pdf_variant column should be added by 0007"
    )


@pytest.mark.asyncio
async def test_templates_pdf_variant_is_not_null(async_engine: AsyncEngine) -> None:
    """After 0007, ``templates.pdf_variant`` MUST be NOT NULL."""

    assert not await _column_is_nullable(async_engine, "templates", "pdf_variant"), (
        "templates.pdf_variant should be NOT NULL post-0007"
    )


@pytest.mark.asyncio
async def test_templates_pdf_variant_default_is_default(
    async_engine: AsyncEngine,
) -> None:
    """The column-level DEFAULT MUST be the literal string ``'default'``."""

    default = await _column_default(async_engine, "templates", "pdf_variant")
    assert default is not None, "pdf_variant has no column_default"
    # Postgres records ``column_default`` as a serialized expression,
    # e.g. ``'default'::character varying``. Substring match keeps the
    # assertion robust to typed-cast formatting differences across
    # Postgres versions while still catching a real default change.
    assert "'default'" in default, (
        f"Expected default 'default' on templates.pdf_variant; got {default!r}"
    )


@pytest.mark.asyncio
async def test_templates_pdf_variant_check_constraint_present(
    async_engine: AsyncEngine,
) -> None:
    """``ck_templates_pdf_variant`` MUST exist and enforce the closed set."""

    async with async_engine.connect() as conn:
        # pg_get_constraintdef gives the canonical SQL of the CHECK,
        # which we substring-match against the closed set values. The
        # name is also load-bearing — frontend / migrations alike key
        # off it.
        result = await conn.execute(
            text(
                "SELECT pg_get_constraintdef(c.oid) "
                "FROM pg_catalog.pg_constraint c "
                "WHERE c.conrelid = 'public.templates'::regclass "
                "  AND c.contype = 'c' "
                "  AND c.conname = 'ck_templates_pdf_variant'"
            ),
        )
        defn = result.scalar_one_or_none()

    assert defn is not None, (
        "ck_templates_pdf_variant CHECK constraint missing on templates"
    )
    # Every variant of the closed set MUST appear in the CHECK
    # expression, in any order Postgres chooses to print.
    for variant in ("default", "corporate", "elegant"):
        assert variant in defn, (
            f"ck_templates_pdf_variant missing variant {variant!r}; "
            f"definition was {defn!r}"
        )


@pytest.mark.asyncio
async def test_templates_pdf_variant_check_rejects_unknown(
    async_engine: AsyncEngine,
) -> None:
    """An INSERT with an unknown variant trips ``ck_templates_pdf_variant``.

    Side-channel proof that the CHECK is wired correctly in addition
    to its presence in the catalog. Uses a savepoint-wrapped INSERT
    so the integrity error doesn't bleed into the wider session.
    """

    # Need a valid user_id to satisfy the FK; insert a throwaway user
    # and template inside a transaction we'll roll back. ``users.id``
    # has no server-side default — the ORM applies a Python UUIDv7 at
    # flush time — so we generate one explicitly here for the raw
    # text() insert. ``uuid.uuid4()`` is sufficient for a transient
    # test row that never leaves this savepoint.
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
                    "email": "ck-test@example.com",
                    "name": "ck-test",
                },
            )

            with pytest.raises(IntegrityError):
                await conn.execute(
                    text(
                        "INSERT INTO templates "
                        "(id, user_id, name, title, pdf_variant) "
                        "VALUES (:tid, :uid, :n, :t, :v)"
                    ),
                    {
                        "tid": template_id,
                        "uid": user_id,
                        "n": "bad-variant",
                        "t": "title",
                        "v": "neon-sparkle",
                    },
                )


@pytest.mark.asyncio
async def test_alembic_head_is_at_or_above_0007(async_engine: AsyncEngine) -> None:
    """The migrated test DB's Alembic head MUST be 0007 OR LATER.

    Same set-containment pattern as the 0002/0003/etc smoke tests —
    expands as new migrations land. Because Alembic revisions are a
    linear chain, any post-0007 head implies 0007 was applied on the
    way there.
    """

    async with async_engine.connect() as conn:
        result = await conn.execute(
            text("SELECT version_num FROM alembic_version"),
        )
        version = result.scalar_one_or_none()

    valid_heads_at_or_above_0007 = {
        "0007_template_pdf_variant",
        "0008_user_profile_fields",
        "0009_template_items_weekdays",
    }
    assert version in valid_heads_at_or_above_0007, (
        f"Alembic head is {version!r}; expected one of "
        f"{sorted(valid_heads_at_or_above_0007)!r}. Did you forget to apply 0007?"
    )
