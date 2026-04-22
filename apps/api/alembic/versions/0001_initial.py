"""initial

Revision ID: 0001_initial
Revises:
Create Date: 2026-04-22 14:00:00.000000

Initial schema for Daymark Milestone 1. Creates all eight tables in
dependency order, installs the ``touch_updated_at`` trigger function,
and wires it up to the single table that carries ``updated_at``
(``templates``). The other seven tables are append-only (see the model
docstrings) and use ``CreatedAtMixin`` alone — they deliberately don't
get the trigger.

UUID primary keys have NO server_default here. UUIDv7 generation is
Python-side (``uuid_utils.uuid7`` via the ``UUIDPrimaryKey`` mixin) so
every INSERT carries the ID from the application layer and the round-trip
doesn't need ``RETURNING`` just to learn the ID we already know.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TOUCH_UPDATED_AT_FN = """
CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    # ---- 0. Trigger function used by every TimestampMixin table. --------
    # Created first so CREATE TRIGGER at the bottom has something to bind to.
    op.execute(_TOUCH_UPDATED_AT_FN)

    # ---- 1. users -------------------------------------------------------
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )

    # ---- 2. templates ---------------------------------------------------
    op.create_table(
        "templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("subtitle", sa.String(length=255), nullable=True),
        sa.Column(
            "paper_size",
            sa.String(length=32),
            server_default=sa.text("'A4'"),
            nullable=False,
        ),
        sa.Column(
            "language",
            sa.String(length=16),
            server_default=sa.text("'es'"),
            nullable=False,
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "layout_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_templates_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_templates")),
    )

    # ---- 3. template_items ---------------------------------------------
    op.create_table(
        "template_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("description", sa.String(length=1024), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("position_index", sa.Integer(), nullable=False),
        sa.Column(
            "roi_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "is_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "type IN ('checkbox', 'text', 'number')",
            name="ck_template_items_type",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["templates.id"],
            name=op.f("fk_template_items_template_id_templates"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_template_items")),
    )
    op.create_index(
        "ix_template_items_tpl_pos",
        "template_items",
        ["template_id", "position_index"],
        unique=False,
    )

    # ---- 4. challenges --------------------------------------------------
    op.create_table(
        "challenges",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.String(length=1024), nullable=True),
        sa.Column("total_days", sa.Integer(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'completed', 'abandoned')",
            name="ck_challenges_status",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_challenges_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_challenges")),
    )

    # ---- 5. page_instances ---------------------------------------------
    op.create_table(
        "page_instances",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_version", sa.Integer(), nullable=False),
        sa.Column("challenge_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("challenge_day", sa.Integer(), nullable=True),
        sa.Column("challenge_total", sa.Integer(), nullable=True),
        sa.Column("display_date", sa.String(length=128), nullable=False),
        sa.Column("iso_date", sa.Date(), nullable=False),
        sa.Column(
            "qr_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("pdf_file_path", sa.String(length=512), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["templates.id"],
            name=op.f("fk_page_instances_template_id_templates"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["challenge_id"],
            ["challenges.id"],
            name=op.f("fk_page_instances_challenge_id_challenges"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_instances")),
    )
    op.create_index(
        "ix_page_instances_iso_date",
        "page_instances",
        ["iso_date"],
        unique=False,
    )

    # ---- 6. scans -------------------------------------------------------
    op.create_table(
        "scans",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_instance_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("image_path", sa.String(length=512), nullable=False),
        sa.Column(
            "processing_status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("raw_cv", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("raw_ocr", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.String(length=2048), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "processing_status IN ('pending', 'processing', 'completed', 'failed', 'needs_review')",
            name="ck_scans_processing_status",
        ),
        sa.ForeignKeyConstraint(
            ["page_instance_id"],
            ["page_instances.id"],
            name=op.f("fk_scans_page_instance_id_page_instances"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scans")),
    )

    # ---- 7. item_results -----------------------------------------------
    op.create_table(
        "item_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_instance_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("template_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scan_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("value_bool", sa.Boolean(), nullable=True),
        sa.Column("value_text", sa.String(length=2048), nullable=True),
        sa.Column("value_number", sa.Numeric(), nullable=True),
        sa.Column("confidence", sa.Numeric(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column(
            "corrected_manually",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('cv', 'ocr', 'manual')",
            name="ck_item_results_source",
        ),
        sa.ForeignKeyConstraint(
            ["page_instance_id"],
            ["page_instances.id"],
            name=op.f("fk_item_results_page_instance_id_page_instances"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["template_item_id"],
            ["template_items.id"],
            name=op.f("fk_item_results_template_item_id_template_items"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scans.id"],
            name=op.f("fk_item_results_scan_id_scans"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item_results")),
        sa.UniqueConstraint(
            "page_instance_id",
            "template_item_id",
            name="uq_item_results_page_item",
        ),
    )

    # ---- 8. audit_logs --------------------------------------------------
    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_audit_logs_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )

    # ---- 9. updated_at trigger on templates -----------------------------
    # Only `templates` carries updated_at; every other table uses the
    # append-only CreatedAtMixin. If a future table adopts TimestampMixin
    # it needs its own CREATE TRIGGER in a follow-up migration.
    op.execute(
        "CREATE TRIGGER trg_templates_touch_updated_at "
        "BEFORE UPDATE ON templates "
        "FOR EACH ROW EXECUTE FUNCTION touch_updated_at();"
    )


def downgrade() -> None:
    # Drop trigger before tables so it doesn't dangle if we run the
    # downgrade against a DB whose trigger was already recreated by hand.
    op.execute("DROP TRIGGER IF EXISTS trg_templates_touch_updated_at ON templates;")

    # Drop in REVERSE dependency order so no FK blocks the DROP TABLE.
    op.drop_table("audit_logs")
    op.drop_table("item_results")
    op.drop_table("scans")
    op.drop_index("ix_page_instances_iso_date", table_name="page_instances")
    op.drop_table("page_instances")
    op.drop_table("challenges")
    op.drop_index("ix_template_items_tpl_pos", table_name="template_items")
    op.drop_table("template_items")
    op.drop_table("templates")
    op.drop_table("users")

    op.execute("DROP FUNCTION IF EXISTS touch_updated_at();")
