"""ORM model for the ``template_items`` table.

A **template item** is a single cell on a printed page — a checkbox, a
free-text field, or a numeric entry. Items belong to a template and are
ordered by ``position_index`` (explicit integer, not relative) because the
printable layout is position-sensitive and we want stable ordering even
when items are inserted or removed later.

``type`` is kept as a CHECK-constrained VARCHAR instead of a PG enum so
adding a new item type is a regular ALTER TABLE rather than the ceremony
of ``ALTER TYPE ... ADD VALUE`` (which can't run inside a transaction in
older Postgres versions).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    import uuid

    from daymark_api.models.template import Template


class TemplateItem(Base, UUIDPrimaryKey, CreatedAtMixin):
    """A single cell on a template's printable layout.

    Attributes:
        template_id: FK to :class:`Template`. ``ON DELETE CASCADE`` — if
            a template is deleted, its items go with it (they have no
            independent meaning).
        label: Short text printed next to the cell (e.g. "Agua 2L").
        description: Optional longer explanation, not always rendered.
        type: One of ``checkbox`` / ``text`` / ``number``. Enforced by a
            named CHECK (``ck_template_items_type``) so dashboards can
            rely on the discriminator without scanning all rows.
        position_index: Rendering order, ascending. Integer (not float)
            and not globally unique — two templates can each have their
            own position 0.
        roi_config: JSONB blob of computer-vision region-of-interest
            hints (bounding boxes used by the scan pipeline to find this
            item in a photographed page). Defaults to ``{}`` so the CV
            worker always sees a dict.
        is_required: Reserved for future validation rules; unused in v1.
        is_active: Soft-delete flag; keeps the row around so
            ``item_results`` pointing at it stay valid.
    """

    __tablename__ = "template_items"
    __table_args__ = (
        CheckConstraint(
            "type IN ('checkbox', 'text', 'number')",
            name="ck_template_items_type",
        ),
        # Lookup pattern: "give me the items of template X in rendering order".
        # The composite index covers that with a single index scan.
        Index(
            "ix_template_items_tpl_pos",
            "template_id",
            "position_index",
        ),
    )

    template_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("templates.id", ondelete="CASCADE"),
        nullable=False,
    )
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    position_index: Mapped[int] = mapped_column(Integer, nullable=False)
    roi_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    is_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )

    template: Mapped["Template"] = relationship("Template", back_populates="items")


__all__ = ["TemplateItem"]
