"""ORM model for the ``page_instances`` table.

A **page instance** is a concrete, dated, printable page generated from a
template. It embeds everything needed to reproduce the PDF later:

* ``template_id`` + ``template_version`` — the version snapshot is
  authoritative, not the current row in ``templates`` (which may have
  been edited since).
* ``challenge_id`` + ``challenge_day`` / ``challenge_total`` — optional,
  only set when the page belongs to a running challenge. Day/total are
  denormalized from the challenge so rendering doesn't need a JOIN.
* ``display_date`` — the **rendered** date string ("Lunes 04 de Abril"),
  stored verbatim so locale changes on the server don't retroactively
  mutate the text printed on archived pages.
* ``iso_date`` — the machine-indexable version for range queries; the
  lookup hot-path is "pages between X and Y", so it carries an explicit
  index (``ix_page_instances_iso_date``).
* ``qr_payload`` — the JSONB blob encoded into the page's QR code,
  kept verbatim so scans can verify the page identity post-facto.
* ``pdf_file_path`` — where the rendered PDF lives (local disk in v1;
  S3-compatible path in future).

Page instances are append-only: the row is written once at render time,
scans attach to it, item_results attach to it, and nothing else mutates.
``CreatedAtMixin`` reflects this contract.
"""

from __future__ import annotations

import uuid
from datetime import date as date_type, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    from daymark_api.models.challenge import Challenge
    from daymark_api.models.item_result import ItemResult
    from daymark_api.models.scan import Scan
    from daymark_api.models.template import Template


class PageInstance(Base, UUIDPrimaryKey, CreatedAtMixin):
    """A rendered, dated, printable page.

    Attributes:
        template_id: FK to :class:`Template`. ``ON DELETE RESTRICT`` —
            deleting the source template would orphan the page's layout
            reference.
        template_version: Snapshot of the template's ``version`` at
            render time. The renderer uses *this*, not
            ``template.version``, so old pages stay reproducible after
            the template evolves.
        challenge_id: FK to :class:`Challenge`, nullable — not every
            page belongs to a challenge.
        challenge_day: 1-based day within the challenge; nullable (only
            meaningful when ``challenge_id`` is set).
        challenge_total: Challenge length at render time, denormalized
            so rendering doesn't need a JOIN.
        display_date: Verbatim date string rendered on the page
            ("Lunes 04 de Abril"); stored so a later locale change does
            not mutate archived pages.
        iso_date: ISO-formatted date used for range queries.
        qr_payload: JSONB blob that the page's QR code encodes;
            the scan pipeline reads it back to identify the page.
        pdf_file_path: Where the rendered PDF lives.
        rendered_at: Timestamp of the most recent successful render. NULL
            on fresh rows; bumped to ``now()`` on every render (including
            re-renders). See ADR-025 for re-render semantics.
    """

    __tablename__ = "page_instances"
    __table_args__ = (
        Index("ix_page_instances_iso_date", "iso_date"),
        # M4 (migration 0002): enforce one page per (challenge, day) at
        # the DB layer so concurrent POST retries for the same day
        # surface as IntegrityError → 409 CONFLICT in the router. NULL
        # challenge_id rows are treated as distinct by Postgres UNIQUE
        # (ad-hoc pages are unconstrained), which is the intended
        # behavior.
        UniqueConstraint(
            "challenge_id",
            "challenge_day",
            name="uq_page_instances_challenge_day",
        ),
    )

    template_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("templates.id", ondelete="RESTRICT"),
        nullable=False,
    )
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    challenge_id: Mapped["uuid.UUID | None"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("challenges.id", ondelete="RESTRICT"),
        nullable=True,
    )
    challenge_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    challenge_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    display_date: Mapped[str] = mapped_column(String(128), nullable=False)
    iso_date: Mapped[date_type] = mapped_column(Date, nullable=False)
    # Nullable from M4 (migration 0002): the row is created before the
    # PDF is rendered / QR payload finalized. Both are filled in by the
    # renderer in a later step of the same request.
    qr_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    pdf_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # M5 (migration 0003): timestamp of the most recent successful render.
    # NULL means "never rendered" (fresh M4 row, not yet sent through the
    # render pipeline). Bumped to ``now()`` on every successful render —
    # including re-renders — so ``template_version`` stays pinned (ADR-025)
    # while ``rendered_at`` tracks the actual output freshness.
    rendered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    template: Mapped["Template"] = relationship(
        "Template",
        back_populates="page_instances",
    )
    challenge: Mapped["Challenge | None"] = relationship(
        "Challenge",
        back_populates="page_instances",
    )
    scans: Mapped[list["Scan"]] = relationship(
        "Scan",
        back_populates="page_instance",
    )
    # ``cascade="all, delete-orphan"`` mirrors the M4 migration's flip of
    # the item_results FK to ``ON DELETE CASCADE`` (migration 0002). The
    # DB enforces the cleanup; this ORM hint keeps in-memory sessions
    # consistent when the page is deleted via the ORM.
    item_results: Mapped[list["ItemResult"]] = relationship(
        "ItemResult",
        back_populates="page_instance",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


__all__ = ["PageInstance"]
