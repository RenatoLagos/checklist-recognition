"""Pydantic schemas for the ``api/scans`` domain (M7).

This module pins the wire shape of the three scan endpoints shipped in
Milestone 7:

* ``POST /api/v1/scans`` — multipart upload returning a 202 envelope.
* ``GET /api/v1/scans/{scan_id}`` — polling endpoint for processing
  status + raw_cv.
* ``PATCH /api/v1/scans/{scan_id}/confirm`` — user-confirms CV results
  and writes them into ``item_results``.

Four schemas live here:

* :class:`ScanCreateResponse` — minimal 202 body. Echoes the
  server-assigned ``scan_id`` so the FE can immediately start polling
  GET /scans/{id} without round-tripping the body shape. The processing
  status is pinned to the literal ``"pending"`` because the upload
  endpoint never returns any other state — the BackgroundTask hasn't
  even started yet.

* :class:`ScanReadResponse` — polling envelope. ``raw_cv`` is populated
  only once the BackgroundTask has classified at least one ROI, so
  the type is ``dict | None``. ``error`` is populated for failed
  scans with a stable code (``qr_not_detected`` / ``qr_unknown_page``
  / ``cv_no_signal`` per spec ``error-handling-a``). ``page_instance_id``
  is nullable for pre-resolution scans (uploaded but QR not yet
  decoded — see migration 0005 + spec ``cross-user-guardrails-b``).

* :class:`ScanConfirmItem` — single value entry in the confirm body.
  Keyed by ``template_item_id``; M7 supports boolean items only
  (ADR-039), so ``value_bool`` is the only payload field — text /
  number items continue to flow through the M4 manual upsert.

* :class:`ScanConfirmRequest` — body of the PATCH confirm. The
  ``delete_image_on_confirm`` flag is a UX affordance that lets the
  user opt-in to deleting the photo after the cv-derived item_results
  are persisted — privacy-friendly default off (we keep the photo in
  case a re-review is needed). The ``scans`` row itself stays — only
  the file on disk is unlinked.

Wire conventions:

* All schemas inherit from :class:`StrictModel` (request) /
  :class:`ReadModel` (response) so the contract behavior matches the
  M2-M6 conventions: unknown fields → 422, ORM-attribute reads on
  responses, ``user_id`` never on the wire.

* UUIDs are typed as :class:`uuid.UUID` so FastAPI handles serialization
  + validation — a bad UUID in the path or body returns 422 with the
  framework's standard message.

* ``processing_status`` on the read response is plain ``str``, not a
  Literal — the DB CHECK already enforces the closed set, and surfacing
  the same closed set on the schema would create a maintenance double-
  booking (every new state added in a future milestone forces two
  edits). Tests pin the values that matter.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from daymark_api.schemas.common import ReadModel, StrictModel


class ScanCreateResponse(ReadModel):
    """Response body for ``POST /api/v1/scans``.

    The 202 echo. ``processing_status`` is pinned to ``"pending"``
    because the BackgroundTask hasn't run yet — the wire contract
    becomes a no-op promise the FE can rely on for routing the user
    onto the polling screen.

    Attributes:
        scan_id: UUIDv7 of the freshly-inserted scans row. The FE uses
            this to construct the GET /scans/{id} polling URL.
        processing_status: Always ``"pending"``. Pinned via Literal so
            tests that validate the wire envelope catch any drift.
    """

    scan_id: UUID
    processing_status: Literal["pending"]


class ScanReadResponse(ReadModel):
    """Response body for ``GET /api/v1/scans/{scan_id}``.

    Polling envelope shaped to match spec ``api-scans-status-a``:

    * ``processing_status`` walks ``pending → processing → (completed |
      needs_review | failed)``.
    * ``raw_cv`` is populated when status ∈ ``{completed, needs_review}``.
    * ``error`` is populated when status == ``failed``.
    * ``page_instance_id`` is null until the BackgroundTask decodes the
      QR (pre-resolution rows, see migration 0005).

    Attributes:
        scan_id: UUIDv7 of this scan.
        processing_status: Plain string mirroring the DB column. The
            CHECK constraint pins the closed set; we don't restate it
            here to avoid double-booking the enum maintenance.
        raw_cv: Optional CV worker output keyed by stringified
            ``template_item_id``. ``None`` until classification runs.
        error: Stable error code (``qr_not_detected`` / ``qr_unknown_page``
            / ``cv_no_signal``) when the scan failed. ``None`` otherwise.
        page_instance_id: Resolved page UUID. ``None`` for pre-resolution
            scans whose QR hasn't decoded yet, OR for ``failed`` scans
            where resolution itself failed.
        created_at: When the scans row was inserted.
        processed_at: When the BackgroundTask finished. ``None`` while
            still pending / processing.
    """

    scan_id: UUID
    processing_status: str
    raw_cv: dict[str, Any] | None = None
    error: str | None = None
    page_instance_id: UUID | None = None
    created_at: datetime
    processed_at: datetime | None = None


class ScanConfirmItem(StrictModel):
    """Single value entry in the confirm body.

    Attributes:
        template_item_id: UUIDv7 of the boolean :class:`TemplateItem`
            being confirmed. Must belong to the page's template (the
            router validates by joining through the scan's resolved
            ``page_instance.template_id``); a foreign id returns 404.
        value_bool: User's confirmed value for the item. May differ
            from the CV-decoded value — the router records that
            divergence as ``corrected_manually=True``.
    """

    template_item_id: UUID
    value_bool: bool


class ScanConfirmRequest(StrictModel):
    """Body of ``PATCH /api/v1/scans/{scan_id}/confirm``.

    Attributes:
        values: List of :class:`ScanConfirmItem`, one per checkbox the
            user is confirming. The list MAY be empty (no-op confirm,
            useful for the ``delete_image_on_confirm`` flow on a scan
            with no boolean items). UPSERT semantics mean re-confirming
            with different values overwrites in place.
        delete_image_on_confirm: When true, the router unlinks the
            file at ``scan.image_path`` AFTER the DB commit succeeds.
            The ``scans`` row itself stays (audit trail of CV decisions).
            Defaults to false because privacy-friendly retention is
            opt-in, not the silent default — we don't want a misclick
            destroying the photo before the user reviewed the result.
    """

    values: list[ScanConfirmItem]
    delete_image_on_confirm: bool = False


__all__ = [
    "ScanConfirmItem",
    "ScanConfirmRequest",
    "ScanCreateResponse",
    "ScanReadResponse",
]
