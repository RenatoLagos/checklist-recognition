"""scans uploaded_by_user_id FK + index

Revision ID: 0004_scans_uploaded_by_user_id
Revises: 0003_page_instance_rendered_at
Create Date: 2026-04-25 08:00:00.000000

Milestone 7 DB prep (ADR-038, design `migration-decision`). The scan
pipeline lands its first user-attributable row: every uploaded scan must
carry the user that uploaded it, so the API layer can scope reads/writes
through the same JOIN pattern every other table uses (ADR-020).

Why ``NOT NULL`` from day one (no two-phase backfill):

* The ``scans`` table currently has zero rows in v1 production — the
  upload endpoint that *creates* scan rows ships in this same milestone
  (M7). Until then, the table is a forward-declared schema slot.
* A two-phase ``ADD COLUMN NULL → backfill → ALTER NOT NULL`` would
  add ceremony for no payload — there is nothing to backfill.
* ``ON DELETE RESTRICT`` (not CASCADE): scans are PII-bearing evidence
  of habit progress. Losing the user without resolving their scans
  first would orphan the JSON blobs we can no longer attribute. The
  application-level "delete user" flow (post-M7) must vacuum scans
  first, then the user.

The downgrade is fully reversible (drop index → drop FK → drop column).
Safe at any point in M7 development since v1 has no scans rows yet.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0004_scans_uploaded_by_user_id"
down_revision: Union[str, None] = "0003_page_instance_rendered_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # NOT NULL from creation: see module docstring — no backfill needed
    # because the table has no rows yet (M7 introduces the upload path).
    op.add_column(
        "scans",
        sa.Column(
            "uploaded_by_user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        op.f("fk_scans_uploaded_by_user_id_users"),
        "scans",
        "users",
        ["uploaded_by_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_scans_uploaded_by_user_id",
        "scans",
        ["uploaded_by_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_scans_uploaded_by_user_id", table_name="scans")
    op.drop_constraint(
        op.f("fk_scans_uploaded_by_user_id_users"),
        "scans",
        type_="foreignkey",
    )
    op.drop_column("scans", "uploaded_by_user_id")
