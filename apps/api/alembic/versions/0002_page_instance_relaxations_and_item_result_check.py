"""page-instance relaxations and item-result exactly-one CHECK

Revision ID: 0002_page_instance_relaxations
Revises: 0001_initial
Create Date: 2026-04-23 16:00:00.000000

Milestone 4 DB prep (ADR-021). This migration only touches two tables
(``page_instances`` and ``item_results``) because M4 is the first
milestone that actually *writes* page instances and item results —
M1's initial schema was shaped for a simpler "render-then-insert" model
that M4 replaces with "insert-now, render-later".

Changes:

1. ``page_instances.pdf_file_path`` becomes NULLABLE. M4 creates the row
   at template-render-intent time, before the PDF has actually been
   rendered to disk. The column is filled in by the renderer in a later
   step of the same request.

2. ``page_instances.qr_payload`` becomes NULLABLE for the same reason —
   the payload is derived from the page ID (UUIDv7) and is finalized
   alongside the PDF render.

3. ``page_instances`` gains ``UNIQUE (challenge_id, challenge_day)``
   → ``uq_page_instances_challenge_day``. This is the belt-and-braces
   guard behind the M4 router's 409 CONFLICT when the client retries
   ``POST /pages`` for the same ``(challenge, day)`` — the check is
   enforced at the DB so a race between concurrent requests cannot
   produce two rows for the same day. NULL ``challenge_id`` rows
   (ad-hoc pages) are *not* constrained: Postgres UNIQUE treats NULLs
   as distinct, matching the "only challenge-bound pages have a unique
   day" semantics we want.

4. ``item_results.page_instance_id`` FK flips from ``ON DELETE RESTRICT``
   to ``ON DELETE CASCADE``. ``DELETE /pages/{id}`` is the M4 cleanup
   surface; with CASCADE the router can issue a single DELETE and let
   the DB clean up child results in the same transaction, avoiding a
   two-round-trip dance that would otherwise need an explicit child
   delete first.

5. ``item_results`` gains ``ck_item_results_exactly_one_value`` —
   a CHECK that exactly one of ``(value_bool, value_text, value_number)``
   is non-NULL. This is **belt-and-suspenders** against the Pydantic
   wire-validator: the user contract returns 422 from the router long
   before a bad row reaches the DB, but any bypass (raw SQL scripts,
   future CV/OCR ingestion bugs, misbehaving migrations) would still be
   blocked at the storage layer and surface as ``IntegrityError``
   → 500 INTERNAL_ERROR via the global exception handler.

The downgrade reverses every step. **Caveat**: if any M4-era rows
with NULL ``pdf_file_path`` or ``qr_payload`` exist at downgrade time,
the re-tightening to NOT NULL will fail. The downgrade is best-effort
and documented as "run after backfilling or dropping M4 rows".
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0002_page_instance_relaxations"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CHECK_EXACTLY_ONE_VALUE = (
    "("
    "(CASE WHEN value_bool   IS NOT NULL THEN 1 ELSE 0 END) + "
    "(CASE WHEN value_text   IS NOT NULL THEN 1 ELSE 0 END) + "
    "(CASE WHEN value_number IS NOT NULL THEN 1 ELSE 0 END)"
    ") = 1"
)


def upgrade() -> None:
    # ---- 1. Relax page_instances.pdf_file_path / qr_payload --------------
    op.alter_column("page_instances", "pdf_file_path", nullable=True)
    op.alter_column("page_instances", "qr_payload", nullable=True)

    # ---- 2. UNIQUE (challenge_id, challenge_day) -------------------------
    # NULL challenge_id rows (ad-hoc pages) are treated as distinct by
    # Postgres UNIQUE — exactly the semantics we want.
    op.create_unique_constraint(
        "uq_page_instances_challenge_day",
        "page_instances",
        ["challenge_id", "challenge_day"],
    )

    # ---- 3. item_results.page_instance_id FK -> CASCADE ------------------
    # Alembic has no "alter FK" primitive; drop + recreate.
    op.drop_constraint(
        "fk_item_results_page_instance_id_page_instances",
        "item_results",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_item_results_page_instance_id_page_instances",
        "item_results",
        "page_instances",
        ["page_instance_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # ---- 4. Exactly-one-value CHECK on item_results ----------------------
    # The project's metadata carries a naming convention
    # ``ck_%(table_name)s_%(constraint_name)s`` (see
    # ``daymark_api.core.base._NAMING_CONVENTION``). Alembic applies the
    # same convention via the metadata-wired context in ``env.py``, so we
    # pass only the *suffix* ``exactly_one_value`` here and let the
    # convention produce the full name ``ck_item_results_exactly_one_value``
    # exactly as the design spec (ADR-021 R3) requires.
    op.create_check_constraint(
        "exactly_one_value",
        "item_results",
        _CHECK_EXACTLY_ONE_VALUE,
    )


def downgrade() -> None:
    # Reverse order of upgrade.

    # ---- 4. Drop exactly-one CHECK ---------------------------------------
    # Same rationale as upgrade: the naming convention expands
    # ``exactly_one_value`` → ``ck_item_results_exactly_one_value``.
    op.drop_constraint(
        "exactly_one_value",
        "item_results",
        type_="check",
    )

    # ---- 3. Flip FK back to RESTRICT -------------------------------------
    op.drop_constraint(
        "fk_item_results_page_instance_id_page_instances",
        "item_results",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_item_results_page_instance_id_page_instances",
        "item_results",
        "page_instances",
        ["page_instance_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    # ---- 2. Drop UNIQUE(challenge_id, challenge_day) ---------------------
    op.drop_constraint(
        "uq_page_instances_challenge_day",
        "page_instances",
        type_="unique",
    )

    # ---- 1. Re-tighten page_instances columns to NOT NULL ----------------
    # Best-effort: if M4-era rows with NULL values still exist this will
    # fail. Document in runbook: "drop or backfill M4 rows before
    # downgrading past 0002".
    op.alter_column("page_instances", "qr_payload", nullable=False)
    op.alter_column("page_instances", "pdf_file_path", nullable=False)
