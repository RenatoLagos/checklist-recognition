"""add template_items.weekdays_mask — per-item recurring weekday filter

Revision ID: 0009_template_items_weekdays
Revises: 0008_user_profile_fields
Create Date: 2026-04-28 09:00:00.000000

Per-item weekdays filter (post-M10 follow-up): a single TemplateItem
should be able to recur on a chosen subset of the seven calendar
weekdays — e.g. a "GYM" item that prints only on Monday / Wednesday /
Friday — instead of always landing on every page of a challenge.

The bitmask is the cheapest representation that fits the use case:
* 7 days → 7 bits → fits in a single integer column (no satellite table).
* All-on (``127`` / ``0b1111111``) is the legacy / default behavior,
  so existing rows stay backwards-compatible without a backfill UPDATE.
* Cheap predicate at render time: a single ``mask & (1 << weekday)``
  bit-test per item, no JOINs.

**Bit convention (LOCKED — bit 0 = Monday, end-to-end):**

* bit 0 → Monday
* bit 1 → Tuesday
* bit 2 → Wednesday
* bit 3 → Thursday
* bit 4 → Friday
* bit 5 → Saturday
* bit 6 → Sunday

This matches Python's ``datetime.date.weekday()`` (0=Monday … 6=Sunday)
so the render handler can use ``page.iso_date.weekday()`` directly
without a translation step. The frontend toggle row is labeled
``L M M J V S D`` (Rioplatense Spanish) and writes the bits in that
same order; the API surface, the DB CHECK, and the renderer all share
the same convention.

Schema delta (additive only):

1. ``ALTER TABLE template_items ADD COLUMN weekdays_mask INTEGER NOT NULL
   DEFAULT 127`` — existing rows pick up ``127`` (all 7 days) at
   column-add time so behavior is unchanged for them. No backfill
   UPDATE needed.
2. ``ALTER TABLE template_items ADD CONSTRAINT
   ck_template_items_weekdays_mask CHECK (weekdays_mask >= 0 AND
   weekdays_mask <= 127)`` — server-side enforcement matching the
   Pydantic ``Field(ge=0, le=127)``. The Pydantic and DB layers both
   reject out-of-range values; the CHECK is the last line of defense
   against a future code path that bypasses the Pydantic validators.

Downgrade is fully REVERSIBLE: drop the constraint then drop the
column. No data is lost on the way down for current deployments
(everyone will be at ``127`` until the frontend ships the toggle row).
After the toggle row ships, downgrading discards user-chosen masks
and reverts behavior to "every item on every day" — same effect as
re-setting every row's mask to 127, which is the default anyway.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
# NOTE: ``revision`` must be ≤ 32 chars so it fits the
# ``alembic_version.version_num VARCHAR(32)`` column the toolkit
# creates by default. Migration 0008 follows the same pattern (file
# name ``0008_user_profile_fields_and_indexes.py`` but ``revision``
# is the shorter ``0008_user_profile_fields``).
revision: str = "0009_template_items_weekdays"
down_revision: Union[str, None] = "0008_user_profile_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- 1. Add the column with a server-side default. -----------------
    # NOT NULL + DEFAULT 127 means every existing row picks up the
    # all-on mask in a single statement — Postgres applies the default
    # at column-add time. No follow-up UPDATE needed.
    #
    # ``127`` is ``0b1111111`` — every weekday bit set, which preserves
    # the legacy "this item shows on every page" behavior for items
    # that were created before this migration ran.
    op.execute(
        "ALTER TABLE template_items "
        "ADD COLUMN weekdays_mask INTEGER NOT NULL DEFAULT 127"
    )

    # ---- 2. CHECK constraint: bound the bitmask to [0, 127]. ----------
    # Mirrors the Pydantic ``Field(ge=0, le=127)`` exactly. Pydantic
    # rejects out-of-range values at the wire boundary (422); this
    # CHECK is the defense-in-depth for any future direct-SQL path
    # (raw text(), seed scripts, manual psql) that might bypass the
    # router.
    #
    # Naming follows the project convention ``ck_{table}_{column}``;
    # the same convention 0007 used for ``ck_templates_pdf_variant``.
    op.execute(
        "ALTER TABLE template_items "
        "ADD CONSTRAINT ck_template_items_weekdays_mask "
        "CHECK (weekdays_mask >= 0 AND weekdays_mask <= 127)"
    )


def downgrade() -> None:
    # ---- 1. Drop the CHECK first — Postgres rejects a column drop
    # while a CHECK references it. IF EXISTS is defensive: if a
    # follow-up migration ever renames the constraint and this
    # downgrade re-runs, the IF EXISTS clause prevents a confusing
    # "constraint not found" abort.
    op.execute(
        "ALTER TABLE template_items "
        "DROP CONSTRAINT IF EXISTS ck_template_items_weekdays_mask"
    )

    # ---- 2. Drop the column. No backfill needed on the way down —
    # the column is going away and the user's chosen masks are
    # discarded. Future re-upgrades default everyone back to ``127``
    # per step 1 of upgrade().
    op.execute(
        "ALTER TABLE template_items DROP COLUMN IF EXISTS weekdays_mask"
    )
