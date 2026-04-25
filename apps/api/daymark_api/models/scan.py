"""ORM model for the ``scans`` table.

A **scan** is a photograph of a printed page uploaded by the user, and
every attempt at extracting structured results from it. One
``page_instance`` can have many scans (retries, multiple cameras, edits).

The pipeline is async: ``processing_status`` walks through
``pending`` → ``processing`` → (``completed`` | ``failed`` |
``needs_review``). The raw CV/OCR blobs are kept in JSONB so a later
worker can re-score or re-classify without requiring a new upload.
``CreatedAtMixin`` reflects the append-only contract — the status
transitions are the only meaningful mutation and are tracked via
``processed_at``, not a generic ``updated_at``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    from daymark_api.models.item_result import ItemResult
    from daymark_api.models.page_instance import PageInstance
    from daymark_api.models.user import User


class Scan(Base, UUIDPrimaryKey, CreatedAtMixin):
    """One photographed page processed through the CV/OCR pipeline.

    Attributes:
        page_instance_id: FK to :class:`PageInstance`. ``ON DELETE
            RESTRICT`` — scans are evidence; losing the source page
            without resolving its scans first would produce orphaned
            JSON blobs we can't map back to reality. Nullable from
            migration 0005 (M7 Phase 3): the upload endpoint inserts a
            row BEFORE the QR is decoded, so the column carries NULL
            until the BackgroundTask resolves the page_id. Pre-
            resolution rows are scoped by ``uploaded_by_user_id``;
            post-resolution rows are scoped via the standard
            ``challenges.user_id`` JOIN.
        uploaded_by_user_id: FK to :class:`User`. ``ON DELETE
            RESTRICT`` (M7 / ADR-038) — scans are PII-bearing; the user
            row that owns them cannot vanish out from under them.
            ``NOT NULL`` from migration 0004 because the upload path
            ships in M7 and there are no pre-existing rows to backfill.
        image_path: Where the uploaded image lives (local disk in v1,
            object storage later). The worker reads from here.
        processing_status: One of ``pending`` / ``processing`` /
            ``completed`` / ``failed`` / ``needs_review``. Enforced by
            ``ck_scans_processing_status``.
        raw_cv: JSONB blob of the CV worker's output (bounding boxes,
            confidences per ROI). Nullable because the ``pending`` and
            ``failed`` states may legitimately have no CV output.
        raw_ocr: JSONB blob of the OCR worker's output. Same
            nullability story as ``raw_cv``.
        error: Human-readable failure detail when ``processing_status``
            is ``failed`` or ``needs_review``.
        processed_at: Timestamp of the transition out of
            ``processing``. Domain-specific; ``updated_at`` would be
            strictly less informative here.
    """

    __tablename__ = "scans"
    __table_args__ = (
        CheckConstraint(
            "processing_status IN ('pending', 'processing', 'completed', 'failed', 'needs_review')",
            name="ck_scans_processing_status",
        ),
    )

    # Nullable from migration 0005 (M7 Phase 3): the BackgroundTask
    # decodes the QR AFTER the row is inserted, so the resolved page_id
    # is NULL between the upload's 202 response and the task completing.
    # See `cross-user-guardrails-b` for the auth implications.
    page_instance_id: Mapped["uuid.UUID | None"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("page_instances.id", ondelete="RESTRICT"),
        nullable=True,
    )
    # M7 / migration 0004 — every scan attributable to its uploader.
    # Not nullable because the upload endpoint that creates scan rows
    # ships in this same milestone, so there is no legacy NULL state to
    # carry. ``ON DELETE RESTRICT`` matches the page-instance FK above:
    # we never silently lose evidence-bearing rows.
    uploaded_by_user_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    image_path: Mapped[str] = mapped_column(String(512), nullable=False)
    processing_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    raw_cv: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    raw_ocr: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    page_instance: Mapped["PageInstance | None"] = relationship(
        "PageInstance",
        back_populates="scans",
    )
    # No back_populates on User: User.scans is a v2 affordance — M7 only
    # needs the forward FK for query-side scoping (``WHERE
    # scans.uploaded_by_user_id = :user_id``). Adding the reverse
    # collection now would force a cascade decision we don't yet need.
    uploaded_by: Mapped["User"] = relationship(
        "User",
        foreign_keys=[uploaded_by_user_id],
    )
    item_results: Mapped[list["ItemResult"]] = relationship(
        "ItemResult",
        back_populates="scan",
    )


__all__ = ["Scan"]
