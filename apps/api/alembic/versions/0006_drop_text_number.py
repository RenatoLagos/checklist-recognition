"""drop text/number support — checkbox-only invariant (post-M7 polish)

Revision ID: 0006_drop_text_number
Revises: 0005_scans_page_inst_nullable
Create Date: 2026-04-25 18:00:00.000000

Promotes M7 ADR-039 from a "scope deferral" to a permanent product call.
v1 will only support boolean (checkbox) template items — text and number
are removed from the schema entirely. This migration is forward-only:
data loss is intentional, not a bug.

Hazards we navigate (in upgrade order):

1. ``item_results`` has FK ``template_item_id`` → ``template_items`` with
   ``ON DELETE RESTRICT`` (M1 default; M4 only changed the
   ``page_instance_id`` cascade). So a bare ``DELETE FROM template_items``
   would fail on any row with a child result. We pre-delete the matching
   ``item_results`` rows first to keep the order safe.

2. The exactly-one-value CHECK on ``item_results``
   (``ck_item_results_exactly_one_value``) references all three
   ``value_*`` columns. Postgres won't let us DROP COLUMN value_text /
   value_number while a CHECK still mentions them, so the CHECK has to
   come off BEFORE the columns.

3. ``template_items.type`` was created in M1 0001 as a
   ``VARCHAR(32) NOT NULL`` with a CHECK constraint, NOT as a Postgres
   ENUM. Confirmed against the live ``daymark`` DB
   (``\\d template_items`` shows ``character varying(32)``; no ENUM
   types matched ``%template%`` / ``%item_type%`` in ``pg_type``). So
   there is NO ``CREATE TYPE`` to drop — the column drop is the entire
   cleanup.

4. **Constraint naming bug from M1 (post-M5 backlog):** the M1 0001
   migration declared CHECK suffixes that the project's metadata
   naming-convention then re-prefixed, producing the doubled name
   ``ck_template_items_ck_template_items_type`` in pg_constraint
   (verified against live DB). Same shape on
   ``ck_item_results_ck_item_results_source``. M4's
   ``ck_item_results_exactly_one_value`` was authored against the
   convention correctly so it lands at the expected single-prefix
   name. We use ``IF EXISTS`` for every DROP CONSTRAINT so the
   migration is robust to either name shape.

5. The ``ON DELETE CASCADE`` from ``item_results.page_instance_id`` →
   ``page_instances.id`` (added in M4 / 0002) is unrelated; we are not
   deleting page_instances here, so no cascade fires.

6. ``ALTER COLUMN value_bool SET NOT NULL`` happens AFTER the column
   drops so the only remaining rows are the ones whose ``value_bool``
   was set (i.e. the original boolean items). Pre-cleanup deletion of
   text/number item_results guarantees no NULL slips through.

Downgrade is INTENTIONALLY UNSUPPORTED. Restoring the columns would not
restore the deleted data — the rows are gone — and reintroducing
text/number support is a product decision, not a database operation.
A downgrade attempt raises NotImplementedError with a clear message so
operators know to use ``alembic stamp`` if they really need to roll the
metadata back.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0006_drop_text_number"
down_revision: Union[str, None] = "0005_scans_page_inst_nullable"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- 1. Delete dev/test item_results pointing at non-boolean items.
    # The ``item_results.template_item_id`` FK is ``ON DELETE RESTRICT``,
    # so without this pre-clean step the next DELETE on
    # ``template_items`` would fail with a 23503 IntegrityError. We
    # match by the ``template_items.type`` column which is still
    # present at this point in the migration.
    op.execute(
        "DELETE FROM item_results "
        "WHERE template_item_id IN ("
        "    SELECT id FROM template_items WHERE type IN ('text', 'number')"
        ")"
    )

    # ---- 2. Delete the text/number template_items themselves.
    # CASCADE on ``page_instances.template_id`` is RESTRICT, but
    # template_items has no children referencing it after step 1. Safe
    # to drop the rows now.
    op.execute(
        "DELETE FROM template_items WHERE type IN ('text', 'number')"
    )

    # ---- 3. Drop the exactly-one-value CHECK on item_results.
    # Must come BEFORE the value_text / value_number column drops so
    # the CHECK predicate can reference them legally during eval. We
    # use IF EXISTS for forward-safety: a re-run after partial failure
    # shouldn't bomb on "constraint already gone".
    op.execute(
        "ALTER TABLE item_results "
        "DROP CONSTRAINT IF EXISTS ck_item_results_exactly_one_value"
    )

    # ---- 4. Drop value_text and value_number columns from item_results.
    # The CHECK from step 3 is gone, so Postgres will let these go
    # without complaint. Surviving rows after step 1 only have
    # ``value_bool`` set, so this is a non-destructive drop for
    # already-clean data.
    op.execute(
        "ALTER TABLE item_results DROP COLUMN IF EXISTS value_text"
    )
    op.execute(
        "ALTER TABLE item_results DROP COLUMN IF EXISTS value_number"
    )

    # ---- 5. Make value_bool NOT NULL.
    # After step 1 every surviving row has a populated ``value_bool``
    # (boolean items always wrote there). The DEFAULT is unchanged
    # (NULL — no server default, the API always supplies a value), but
    # nullability flips so the schema declares the new invariant
    # outright: a result MUST carry a checkbox value, period.
    op.execute(
        "ALTER TABLE item_results ALTER COLUMN value_bool SET NOT NULL"
    )

    # ---- 6. Drop the type CHECK on template_items.
    # Two possible names due to the M1 0001 naming-convention bug:
    # ``ck_template_items_type`` (intended) vs
    # ``ck_template_items_ck_template_items_type`` (actual on live
    # DBs). IF EXISTS handles both — first DROP fires whichever is
    # present, second DROP is a no-op.
    op.execute(
        "ALTER TABLE template_items "
        "DROP CONSTRAINT IF EXISTS ck_template_items_type"
    )
    op.execute(
        "ALTER TABLE template_items "
        "DROP CONSTRAINT IF EXISTS ck_template_items_ck_template_items_type"
    )

    # ---- 7. Drop the type column from template_items.
    # Now that the CHECK is gone, the column itself can go. The
    # remaining shape is ``{label, description, position_index,
    # roi_config, is_required, is_active}`` — every row is implicitly
    # a checkbox.
    op.execute(
        "ALTER TABLE template_items DROP COLUMN IF EXISTS type"
    )

    # ---- 8. Drop the (hypothetical) Postgres ENUM type.
    # M1 used VARCHAR(32) + CHECK, not CREATE TYPE, so this is a
    # belt-and-braces no-op on every known DB. Kept here so a future
    # operator who inspects this migration learns the intent ("if
    # there were an ENUM, it would go now") and so any side-loaded DB
    # that DID materialize the ENUM via custom DDL can be cleaned up
    # by the same migration. IF EXISTS guarantees the no-op semantics
    # on the canonical schema.
    op.execute(
        "DROP TYPE IF EXISTS template_item_type"
    )


def downgrade() -> None:
    # ---- Forward-only: data is GONE.
    # Re-adding the columns would not bring back the deleted rows, and
    # reintroducing text/number support is a product decision that
    # belongs in a future, deliberate migration — not a knee-jerk
    # rollback. We refuse to "undo" silently.
    raise NotImplementedError(
        "0006 is destructive: text/number support has been permanently "
        "removed per the checkbox-only product call (ADR-039 promoted "
        "to invariant). To restore those features, ship a fresh "
        "migration that re-adds the columns AND addresses the data "
        "loss separately."
    )
