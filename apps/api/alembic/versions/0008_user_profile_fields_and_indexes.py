"""add users.avatar_url + users.bio + 3 FK indexes for landing aggregation

Revision ID: 0008_user_profile_fields
Revises: 0007_template_pdf_variant
Create Date: 2026-04-27 07:30:00.000000

Milestone 10 (Profile + Landing) DB prep. The new ``GET /api/v1/landing``
endpoint aggregates data across ``users`` + ``challenges`` + ``page_instances``
+ ``scans`` + ``item_results`` to render the user's home page. Two
concerns drive this migration:

1. **Profile fields on ``users``.** The landing header renders an avatar
   + display_name + bio. ``display_name`` already exists from the
   initial schema (``String(255)`` NOT NULL — left untouched). We only
   add the two missing columns:

   * ``avatar_url VARCHAR(1024) NULL`` — user-supplied URL or local path
     to a profile image. Nullable because v1 ships without an upload
     endpoint; the UI falls back to a placeholder when the column is
     NULL.
   * ``bio TEXT NULL`` — free-form short description shown under the
     name. Nullable for the same reason: v1 has no edit affordance, the
     existing seeded user starts with NULL.

   Both are NULLABLE with **no server-side default**, so the existing
   single-user stub row stays valid across the migration without an
   explicit backfill UPDATE — Postgres fills NULLs in the new columns
   for every existing row at column-add time.

2. **FK indexes for the aggregation hot path.** The landing service
   walks ``challenges → page_instances → (scans, item_results)`` for
   one user. None of those FK columns currently carry an index:

   * ``ix_page_instances_challenge_id`` covers the
     "all pages for this challenge" lookup that the per-challenge card
     and heatmap both issue.
   * ``ix_scans_page_instance_id`` covers the
     "did this page get any scans?" filter that the per-day percent
     calculation depends on.
   * ``ix_item_results_page_instance_id`` covers the
     "checked items per page" sum — the numerator of the per-day
     percentage.

   With v1's data volume these queries are still trivially fast on a
   seq scan, but the cost of adding the indexes now is zero (the
   tables hold a few hundred rows total) and the cost of forgetting
   them grows linearly forever after. Mirrors the same logic 0004 used
   for ``ix_scans_uploaded_by_user_id``.

Schema delta (additive only):

* ``ALTER TABLE users ADD COLUMN avatar_url VARCHAR(1024) NULL``
* ``ALTER TABLE users ADD COLUMN bio TEXT NULL``
* ``CREATE INDEX ix_page_instances_challenge_id ON page_instances (challenge_id)``
* ``CREATE INDEX ix_scans_page_instance_id ON scans (page_instance_id)``
* ``CREATE INDEX ix_item_results_page_instance_id ON item_results (page_instance_id)``

Downgrade is fully REVERSIBLE: drop the 3 indexes then drop the 2
columns. No data is lost on the way down (the columns are NULL for
every row today; user-typed bios that exist by the time someone runs
``downgrade`` would be discarded — but v1 has no edit affordance, so
on any current deployment the downgrade is a strict no-op for data).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0008_user_profile_fields"
down_revision: Union[str, None] = "0007_template_pdf_variant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- 1. users.avatar_url -------------------------------------------
    # Nullable, no server-side default. The existing single-user stub
    # row picks up NULL automatically — no follow-up UPDATE needed.
    # 1024 chars covers a long URL or filesystem path comfortably; the
    # Pydantic ``ProfileOut`` schema mirrors the same upper bound.
    op.add_column(
        "users",
        sa.Column("avatar_url", sa.String(length=1024), nullable=True),
    )

    # ---- 2. users.bio --------------------------------------------------
    # ``Text`` (unbounded) instead of a fixed VARCHAR because the bio
    # is render-only free-form copy and we have no UX reason to truncate
    # it at the DB level. The schema layer caps the wire length if a
    # future edit endpoint ships.
    op.add_column(
        "users",
        sa.Column("bio", sa.Text(), nullable=True),
    )

    # ---- 3. FK index: page_instances.challenge_id ----------------------
    # Covers "find every page belonging to this challenge", the spine
    # of the per-challenge progress, current-streak, and heatmap
    # calculations in services/landing.py.
    op.create_index(
        "ix_page_instances_challenge_id",
        "page_instances",
        ["challenge_id"],
        unique=False,
    )

    # ---- 4. FK index: scans.page_instance_id ---------------------------
    # Covers "did this page receive any scans?" — the per-day percent
    # computation needs to know which pages are "effective days" before
    # it bothers counting checked items.
    op.create_index(
        "ix_scans_page_instance_id",
        "scans",
        ["page_instance_id"],
        unique=False,
    )

    # ---- 5. FK index: item_results.page_instance_id --------------------
    # Covers "sum of checked items on this page" — the numerator of the
    # per-day percentage calculation.
    op.create_index(
        "ix_item_results_page_instance_id",
        "item_results",
        ["page_instance_id"],
        unique=False,
    )


def downgrade() -> None:
    # Drop in REVERSE order of the upgrade so the rollback walks
    # symmetrically. Indexes first (they're cheap and only depend on
    # the live columns), then the two new columns.

    # ---- 1. Drop FK indexes (reverse of upgrade steps 3–5) -------------
    op.drop_index(
        "ix_item_results_page_instance_id", table_name="item_results"
    )
    op.drop_index("ix_scans_page_instance_id", table_name="scans")
    op.drop_index(
        "ix_page_instances_challenge_id", table_name="page_instances"
    )

    # ---- 2. Drop the two profile columns -------------------------------
    # ``bio`` first then ``avatar_url`` to mirror reverse insertion
    # order. No data preservation needed: v1 has no edit endpoint, so
    # any deployment running the downgrade today loses only NULLs.
    op.drop_column("users", "bio")
    op.drop_column("users", "avatar_url")
