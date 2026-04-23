"""page-instance rendered_at timestamp

Revision ID: 0003_page_instance_rendered_at
Revises: 0002_page_instance_relaxations
Create Date: 2026-04-23 18:00:00.000000

Milestone 5 DB prep (ADR-025). The renderer is idempotent — POST
``/pages/{id}/render`` may be called multiple times for the same page
instance and must produce a valid PDF every time. To distinguish "row
exists but has never been rendered" from "row exists and was last
rendered at T", we add a nullable ``rendered_at`` timestamp.

Semantics:

* NULL on fresh rows (the M4 create-then-render flow inserts with NULL).
* Bumped to ``now()`` on every successful render, including re-renders.
* ``template_version`` is pinned at page creation and NOT mutated on
  re-render — the re-render always uses the CURRENT template items
  (render-from-current; debt flagged in ADR-025). Only ``rendered_at``
  moves on each render.

The column is nullable, so no data migration is needed — existing
page_instances rows stay NULL until their first render.

The downgrade simply drops the column. This is null-safe: no other
schema references ``rendered_at`` and no data exists in the column
at migration time beyond M5-era renders, which are recoverable by
re-rendering.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0003_page_instance_rendered_at"
down_revision: Union[str, None] = "0002_page_instance_relaxations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ``rendered_at`` is nullable on purpose: page_instances rows are
    # created at render-INTENT time (M4) and the column is only bumped
    # after a successful render (M5). No server default — the renderer
    # sets the timestamp explicitly via ``func.now()`` at commit time so
    # it matches the wall clock of the render, not the INSERT.
    op.add_column(
        "page_instances",
        sa.Column(
            "rendered_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("page_instances", "rendered_at")
