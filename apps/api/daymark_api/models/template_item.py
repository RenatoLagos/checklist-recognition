"""ORM model for the ``template_items`` table.

A **template item** is a single cell on a printed page — always a
checkbox in v1. Items belong to a template and are ordered by
``position_index`` (explicit integer, not relative) because the
printable layout is position-sensitive and we want stable ordering even
when items are inserted or removed later.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):**
v1 supports a single item type — a printable checkbox cell — and
neither the ORM nor the DB carries a ``type`` discriminator anymore.
Migration 0006 dropped the ``type`` column and its CHECK constraint;
any future second item type would land as a fresh column + migration,
not a resurrection of the old polymorphic shape. See
``docs/DB_SCHEMA.md`` and the ``polish-checkbox-only`` archive for the
rationale.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    from daymark_api.models.template import Template


class TemplateItem(Base, UUIDPrimaryKey, CreatedAtMixin):
    """A single checkbox cell on a template's printable layout.

    Attributes:
        template_id: FK to :class:`Template`. ``ON DELETE CASCADE`` — if
            a template is deleted, its items go with it (they have no
            independent meaning).
        label: Short text printed next to the cell (e.g. "Agua 2L").
        description: Optional longer explanation, not always rendered.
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
