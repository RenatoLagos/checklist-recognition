"""scans.page_instance_id → NULLABLE for pre-resolution upload state

Revision ID: 0005_scans_page_instance_id_nullable
Revises: 0004_scans_uploaded_by_user_id
Create Date: 2026-04-25 09:00:00.000000

Milestone 7 / Phase 3 DB prep (design `background-task-orchestration`,
spec `cross-user-guardrails-b`).

The M7 upload endpoint (POST /api/v1/scans) inserts a row BEFORE the
QR has been decoded — the BackgroundTask runs `process_scan` after the
202 response is sent, decodes the QR, and only then resolves the
``page_instance.id``. Until that resolution lands, the column has no
meaningful value and must hold NULL.

We were going to keep this NOT NULL with a placeholder UUID, but that
fights the spec: ``Pre-resolution scan (own)`` requires the API to
serve a 200 with ``processing_status='pending'`` and
``page_instance_id=NULL`` for the uploader's own pre-resolution row.
A placeholder UUID would either need a sentinel page row or a
``cv_no_signal``-flavored hack — both worse than relaxing the column.

Authorization is preserved by ``uploaded_by_user_id`` (NOT NULL from
0004) — the GET endpoint scopes by uploader for pre-resolution rows
and by ``challenges.user_id`` JOIN once ``page_instance_id`` is set,
matching `cross-user-guardrails-b`.

Index ``ix_scans_page_instance_id`` (the implicit FK index, if any)
is unaffected; relaxing NOT NULL does not require dropping/recreating
it. Postgres' B-tree happily indexes NULLs.

The downgrade rejects rows where ``page_instance_id IS NULL`` (no way
to invent a value), so a downgrade only succeeds if every scan row has
been resolved. This matches the M7 invariant: a healthy pipeline
eventually resolves or fails every scan, leaving no perpetual NULLs.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0005_scans_page_inst_nullable"
down_revision: Union[str, None] = "0004_scans_uploaded_by_user_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Relax the NOT NULL — see module docstring for the why. The FK and
    # index stay; only the nullability changes.
    op.alter_column(
        "scans",
        "page_instance_id",
        existing_type=sa.dialects.postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    # Reverse direction is only safe when no NULLs are present. Postgres
    # ALTER COLUMN ... SET NOT NULL fails with NOT NULL violation if any
    # row still has NULL, which is the desired safety net — no silent
    # data corruption on rollback.
    op.alter_column(
        "scans",
        "page_instance_id",
        existing_type=sa.dialects.postgresql.UUID(as_uuid=True),
        nullable=False,
    )
