"""add templates.pdf_variant — closed set of PDF design variants

Revision ID: 0007_template_pdf_variant
Revises: 0006_drop_text_number
Create Date: 2026-04-25 19:00:00.000000

Phase 4 (3 PDF variants): the renderer ships three distinct decorative
designs — ``default`` (current teal look), ``corporate`` (formal navy
band + zebra rows), and ``elegant`` (italic-serif bordeaux). Templates
pick one via the new ``pdf_variant`` column; the API render endpoint
reads the column and threads the value to the renderer.

The variants share the SAME layout (margins, header, item row, checkbox
geometry) — they differ ONLY in decorative CSS. So this migration is
purely a column-add + CHECK constraint; no geometry tables, no separate
``variants`` reference table, no second migration to wire the renderer.

Schema delta:
1. ``ALTER TABLE templates ADD COLUMN pdf_variant VARCHAR(20) NOT NULL
   DEFAULT 'default'`` — existing rows are populated with the canonical
   default by the column-level default; no backfill statement needed.
2. ``ALTER TABLE templates ADD CONSTRAINT ck_templates_pdf_variant
   CHECK (pdf_variant IN ('default', 'corporate', 'elegant'))`` —
   server-side enforcement matching the Pydantic ``PdfVariant`` literal.

Downgrade is REVERSIBLE: drop the constraint then drop the column.
Unlike 0006 (forward-only because data was permanently destroyed), 0007
adds a column with a default — rolling back loses the user's variant
choice (everyone resets to default on next render) but no other data
is lost. The downgrade refrains from re-applying any default to existing
rows because the column itself is going away.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0007_template_pdf_variant"
down_revision: Union[str, None] = "0006_drop_text_number"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- 1. Add the column with a server-side default.
    # NOT NULL + DEFAULT 'default' means existing rows pick up the
    # canonical default in a single statement — Postgres applies the
    # default at column-add time. No follow-up UPDATE needed.
    op.execute(
        "ALTER TABLE templates "
        "ADD COLUMN pdf_variant VARCHAR(20) NOT NULL DEFAULT 'default'"
    )

    # ---- 2. CHECK constraint: enforce the closed set on the DB.
    # Mirrors the Pydantic ``PdfVariant`` literal exactly. Adding a new
    # variant is a four-step ship (literal, tuple, CSS file, this
    # CHECK) — the constraint here is the last line of defense if any
    # earlier layer drifts.
    op.execute(
        "ALTER TABLE templates "
        "ADD CONSTRAINT ck_templates_pdf_variant "
        "CHECK (pdf_variant IN ('default', 'corporate', 'elegant'))"
    )


def downgrade() -> None:
    # ---- 1. Drop the CHECK first — Postgres rejects a column drop
    # while a CHECK references it. IF EXISTS is defensive: if a
    # follow-up migration ever renames the constraint and this
    # downgrade re-runs, the IF EXISTS clause prevents a confusing
    # "constraint not found" abort.
    op.execute(
        "ALTER TABLE templates "
        "DROP CONSTRAINT IF EXISTS ck_templates_pdf_variant"
    )

    # ---- 2. Drop the column. No backfill needed on the way down —
    # the column is going away and the user's variant choice is
    # discarded. Future re-upgrades default everyone back to
    # ``'default'`` per step 1 of upgrade().
    op.execute(
        "ALTER TABLE templates DROP COLUMN IF EXISTS pdf_variant"
    )
