"""ORM model for the ``item_results`` table.

An **item result** is the final, possibly-corrected value for one
template item on one page instance. Exactly one result per
(page_instance, template_item) pair — enforced by
``uq_item_results_page_item`` — because the result is a **decision**, not
a history of attempts (the history lives in ``scans``).

A result can come from three sources:

* ``cv`` — the computer-vision worker ticked a checkbox off the photo.
* ``ocr`` — the text/number extractor read the handwriting.
* ``manual`` — the user entered or corrected the value directly.

``source`` is guarded by a named CHECK (``ck_item_results_source``).
``corrected_manually`` is a boolean "did a human override this" flag,
orthogonal to source — e.g. a value that started as ``cv`` and was then
edited by the user is still recorded with ``source='cv'`` but
``corrected_manually=True``. This lets analytics distinguish "the CV
pipeline nailed it" from "the CV pipeline got it wrong and we fixed it".

The three ``value_*`` columns are all nullable because different template
item types carry their answer in different typed columns (checkbox =
bool, text = string, number = numeric). Exactly one is meaningful per
row, inferred from the corresponding ``template_item.type``.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    from daymark_api.models.page_instance import PageInstance
    from daymark_api.models.scan import Scan
    from daymark_api.models.template_item import TemplateItem


class ItemResult(Base, UUIDPrimaryKey, CreatedAtMixin):
    """Final value for one template item on one page instance.

    Attributes:
        page_instance_id: FK to :class:`PageInstance`. ``ON DELETE
            RESTRICT`` — losing the page without archiving results first
            would erase the primary signal for analytics.
        template_item_id: FK to :class:`TemplateItem`. ``ON DELETE
            RESTRICT`` — the item defines what the value *means*
            (type, label); deleting it without handling its results
            would strand numbers with no unit.
        scan_id: FK to :class:`Scan`. Nullable and ``ON DELETE SET
            NULL`` — manual-entry rows have no scan, and a scan can be
            deleted (e.g. user-purged a photo) without destroying the
            result it produced.
        value_bool: Set when ``template_item.type == 'checkbox'``.
        value_text: Set when ``template_item.type == 'text'``.
        value_number: Set when ``template_item.type == 'number'``.
            Numeric (arbitrary precision) to avoid float surprises in
            later aggregations.
        confidence: Worker-reported confidence (0.0 — 1.0) when source
            is ``cv`` or ``ocr``. Nullable for ``manual``.
        source: One of ``cv`` / ``ocr`` / ``manual``. Enforced by
            ``ck_item_results_source``.
        corrected_manually: True if a human ever overrode the
            auto-extracted value. Orthogonal to ``source`` — see
            module docstring.
    """

    __tablename__ = "item_results"
    __table_args__ = (
        CheckConstraint(
            "source IN ('cv', 'ocr', 'manual')",
            name="ck_item_results_source",
        ),
        # Enforces "one result per (page, item)" — the decision is
        # singular even if many scans fed it.
        UniqueConstraint(
            "page_instance_id",
            "template_item_id",
            name="uq_item_results_page_item",
        ),
    )

    # ``ondelete="CASCADE"`` set by M4 (migration 0002): deleting a
    # page_instance via DELETE /pages/{id} cleans up its child results
    # in the same DB round-trip. Previously RESTRICT (M1) — see design
    # doc ADR-021.
    page_instance_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("page_instances.id", ondelete="CASCADE"),
        nullable=False,
    )
    template_item_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("template_items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    scan_id: Mapped["uuid.UUID | None"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("scans.id", ondelete="SET NULL"),
        nullable=True,
    )
    value_bool: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    value_text: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    value_number: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    corrected_manually: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    page_instance: Mapped["PageInstance"] = relationship(
        "PageInstance",
        back_populates="item_results",
    )
    template_item: Mapped["TemplateItem"] = relationship("TemplateItem")
    scan: Mapped["Scan | None"] = relationship("Scan", back_populates="item_results")


__all__ = ["ItemResult"]
