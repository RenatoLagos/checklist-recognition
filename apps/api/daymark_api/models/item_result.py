"""ORM model for the ``item_results`` table.

An **item result** is the final, possibly-corrected value for one
template item on one page instance. Exactly one result per
(page_instance, template_item) pair — enforced by
``uq_item_results_page_item`` — because the result is a **decision**, not
a history of attempts (the history lives in ``scans``).

A result can come from three sources:

* ``cv`` — the computer-vision worker ticked a checkbox off the photo.
* ``ocr`` — reserved for future text/number ingestion (no v1 surface).
* ``manual`` — the user entered or corrected the value directly.

``source`` is guarded by a named CHECK (``ck_item_results_source``).
``corrected_manually`` is a boolean "did a human override this" flag,
orthogonal to source — e.g. a value that started as ``cv`` and was then
edited by the user is still recorded with ``source='cv'`` but
``corrected_manually=True``. This lets analytics distinguish "the CV
pipeline nailed it" from "the CV pipeline got it wrong and we fixed it".

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):**
v1 carries a single checkbox value column — ``value_bool`` is NOT NULL
and is the only ``value_*`` column on the table. Migration 0006
dropped ``value_text`` and ``value_number`` plus the
``ck_item_results_exactly_one_value`` CHECK that previously enforced
the polymorphic exactly-one-of contract. See ``docs/DB_SCHEMA.md`` and
the ``polish-checkbox-only`` archive for the rationale.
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
    """Final checkbox value for one template item on one page instance.

    Attributes:
        page_instance_id: FK to :class:`PageInstance`. ``ON DELETE
            CASCADE`` (set by M4 migration 0002) — deleting a page
            cleans up its child results in the same round-trip.
        template_item_id: FK to :class:`TemplateItem`. ``ON DELETE
            RESTRICT`` — the item defines what the value *means*
            (label); deleting it without handling its results would
            strand orphan rows.
        scan_id: FK to :class:`Scan`. Nullable and ``ON DELETE SET
            NULL`` — manual-entry rows have no scan, and a scan can be
            deleted (e.g. user-purged a photo) without destroying the
            result it produced.
        value_bool: The checkbox value. NOT NULL (post-M7 polish):
            every row carries a boolean answer.
        confidence: Worker-reported confidence (0.0 — 1.0) when source
            is ``cv``. Nullable for ``manual``.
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
    # NOT NULL after migration 0006 — checkbox-only invariant.
    value_bool: Mapped[bool] = mapped_column(Boolean, nullable=False)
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
