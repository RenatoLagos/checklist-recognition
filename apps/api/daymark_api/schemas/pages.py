"""Pydantic schemas for the ``api/pages`` domain (M4).

This module pins the wire shape of every request and response the
``/api/v1/challenges/{id}/pages`` and ``/api/v1/pages/{id}`` routers
emit, plus the nested ``PUT /pages/{id}/items/{template_item_id}``
item-result upsert endpoint.

Four schemas live here:

* :class:`PageInstanceCreate` — strict request body for
  ``POST /challenges/{challenge_id}/pages``. The ``challenge_id`` is
  resolved from the path, NOT the body. ``template_id`` IS on the wire
  because :class:`~daymark_api.models.challenge.Challenge` does not
  carry a ``template_id`` column in v1 (see DEVIATION note below); the
  router snapshots ``template.version`` into ``template_version`` at
  render time so old pages stay reproducible.

* :class:`PageInstanceRead` — permissive response body for every
  page-returning handler. Inherits
  :class:`~daymark_api.schemas.common.ReadModel`
  (``from_attributes=True``). ``item_results`` is an eager-loaded array
  so detail reads do not incur a second round-trip.

* :class:`ItemResultUpsertRequest` — strict body for the PUT upsert
  endpoint. Declares three optional value columns (``value_bool``,
  ``value_text``, ``value_number``) and enforces the
  **exactly-one-non-null** invariant at the wire boundary via
  :func:`~pydantic.model_validator`. Mirrors the DB
  ``ck_item_results_exactly_one_value`` CHECK per ADR-021 —
  belt-and-suspenders: Pydantic catches bad input at 422, the DB CHECK
  is a last-line bypass guard that would only ever fire if raw SQL
  slipped around the API layer. ``source`` is NOT accepted from the
  wire — the router hardcodes ``source='manual'`` because M4 has no
  CV/OCR ingestion path yet (proposal NG3).

* :class:`ItemResultRead` — permissive response body for any endpoint
  that returns an item result (today the PUT upsert + the nested array
  on :class:`PageInstanceRead`).

Design notes
------------

* **DEVIATION from design #331** ("POST body `{challenge_day, iso_date,
  display_date}`"): :class:`~daymark_api.models.challenge.Challenge`
  has no ``template_id`` column, so the router cannot resolve which
  template the page belongs to without client input. The wire contract
  therefore accepts ``template_id`` in the body. ``template_version``
  is snapshotted from the resolved template's ``version`` field —
  clients never provide it. This matches the intent of the design
  ("template_version is a snapshot at creation") without inventing a
  non-existent ``challenge.template_id`` relationship.

* **``display_date`` is required** because
  :class:`~daymark_api.models.page_instance.PageInstance.display_date`
  is NOT NULL at the DB layer (migration 0001). The renderer in M5 will
  populate this from the locale formatter; M4 clients pass the rendered
  string verbatim.

* **``challenge_total`` is snapshotted** from
  ``challenge.total_days`` at create time. It is denormalized on the
  page for rendering, matching the intent of the ``challenge_total``
  column.

* **``pdf_file_path`` / ``qr_payload`` are always None on M4**
  (proposal NG1 / NG2 — no PDF rendering, no QR encoding yet).
  Declared nullable in :class:`PageInstanceRead` so future milestones
  can populate them without a wire-shape change.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import Field, model_validator

from daymark_api.schemas.common import (
    ItemResultSource,
    ReadModel,
    StrictModel,
)


class PageInstanceCreate(StrictModel):
    """Request body for ``POST /api/v1/challenges/{challenge_id}/pages``.

    Server-controlled fields (``id``, ``challenge_id``,
    ``template_version``, ``challenge_total``, ``pdf_file_path``,
    ``qr_payload``, ``created_at``) are intentionally absent from this
    schema. ``StrictModel`` turns any undeclared key in the payload
    into a 422 — a client attempting to forge ``challenge_id`` (the
    owner of the page) gets a clean validation error instead of
    silently shadowing the path-derived parent.

    Attributes:
        template_id: UUIDv7 of the template whose layout this page
            renders. Required because the v1
            :class:`~daymark_api.models.challenge.Challenge` model has
            no ``template_id`` column — the association is pinned at
            page-creation time. The router validates that the template
            is owned by the current user (cross-user template_id → 404).
        challenge_day: 1-based day within the challenge. ``ge=1``
            because day zero is always a client bug. Upper bound
            (``<= challenge.total_days``) is enforced at the router
            because it depends on per-challenge dynamic context that
            no schema can access.
        iso_date: ISO-formatted machine-indexable date (used by future
            range queries; M5+ hot path).
        display_date: Verbatim rendered date string ("Lunes 04 de
            Abril") that appears on the printed page. Stored as-is so a
            later locale change does not mutate archived pages.
    """

    template_id: UUID
    challenge_day: int = Field(..., ge=1)
    iso_date: date
    display_date: str = Field(..., min_length=1, max_length=128)


class ItemResultRead(ReadModel):
    """Response body for any endpoint that returns an item_result.

    Inherits ``from_attributes=True`` via :class:`ReadModel` so the
    handler passes an ORM instance directly to
    ``ItemResultRead.model_validate(result)``.

    Exactly one of ``value_bool`` / ``value_text`` / ``value_number``
    is non-null per row (enforced at the DB by
    ``ck_item_results_exactly_one_value`` and at the wire by
    :class:`ItemResultUpsertRequest`). Clients that need type
    dispatch can read ``template_item.type`` from the parent template
    — this schema deliberately does NOT echo that field, because the
    owning template_item carries it and denormalizing would invite
    drift.

    Attributes:
        id: UUIDv7 primary key.
        template_item_id: FK to the :class:`TemplateItem` whose cell
            this result fills. The result's type (bool/text/number) is
            implied by the target item's declared ``type``.
        source: ``cv`` / ``ocr`` / ``manual``. Hardcoded to
            ``'manual'`` on every M4 write (no CV/OCR path yet).
        value_bool: Set when the target item's ``type`` is
            ``'checkbox'``; null otherwise.
        value_text: Set when the target item's ``type`` is ``'text'``;
            null otherwise. Empty string inputs are normalized to NULL
            by the router before the write lands.
        value_number: Set when the target item's ``type`` is
            ``'number'``; null otherwise.
        created_at: Timezone-aware creation timestamp.
    """

    id: UUID
    template_item_id: UUID
    source: ItemResultSource
    value_bool: bool | None = None
    value_text: str | None = None
    value_number: Decimal | None = None
    created_at: datetime


class PageInstanceRead(ReadModel):
    """Response body for every ``/api/v1/pages`` read handler.

    ``user_id`` is intentionally absent — v1 is single-user and the
    owner is implied by auth context; the test
    :func:`test_openapi_no_endpoint_leaks_user_id` fails if any
    request/response schema declares it.

    Attributes:
        id: UUIDv7 primary key.
        challenge_id: FK to the parent challenge. Non-nullable at the
            wire: M4 rejects standalone (challenge-less) pages per
            proposal NG4, so the column is always populated on any
            page reachable through this router.
        template_id: FK to the rendered template. Snapshot — once the
            page exists the ``template_id`` is pinned even if the user
            later switches the challenge's working template.
        template_version: ``template.version`` as of the page's create
            call. Rendering is driven by the snapshot so archived
            pages stay reproducible after the template evolves.
        challenge_day: 1-based day index within the challenge.
        challenge_total: Length of the challenge at render time
            (denormalized from ``challenge.total_days``).
        iso_date: ISO-formatted machine-indexable date.
        display_date: Verbatim rendered date string.
        pdf_file_path: Path to the rendered PDF; null until the M5
            renderer populates it via ``POST /pages/{id}/render``.
        qr_payload: JSONB blob encoded into the page's QR code; always
            null on M4 (proposal NG2 — no QR encoder yet).
        rendered_at: Timestamp of the most recent successful render.
            Null on fresh rows (never rendered); bumped on every
            successful ``POST /pages/{id}/render`` call. See ADR-025
            for re-render semantics.
        item_results: Eager-loaded list of :class:`ItemResultRead`
            rows. Ordered by underlying
            :class:`TemplateItem.position_index` ASC at the handler
            layer so the cell order on the wire matches the
            rendered page.
        created_at: Timezone-aware creation timestamp.
    """

    id: UUID
    challenge_id: UUID
    template_id: UUID
    template_version: int
    challenge_day: int
    challenge_total: int | None = None
    iso_date: date
    display_date: str
    pdf_file_path: str | None = None
    qr_payload: dict[str, Any] | None = None
    rendered_at: datetime | None = None
    item_results: list[ItemResultRead] = Field(default_factory=list)
    created_at: datetime


class ItemResultUpsertRequest(StrictModel):
    """Request body for ``PUT /api/v1/pages/{page_id}/items/{template_item_id}``.

    Exactly one of the three ``value_*`` fields MUST be non-null — the
    :func:`~pydantic.model_validator` below raises 422 otherwise.
    ``source`` is NOT on the wire: the router hardcodes
    ``source='manual'`` because M4 has no automated ingestion path
    (proposal NG3). A client attempting to pass ``source`` in the body
    triggers 422 via ``StrictModel.extra='forbid'``.

    The exactly-one-of invariant is also enforced at the DB layer via
    ``ck_item_results_exactly_one_value`` (ADR-021) — belt-and-
    suspenders. The wire validator is the user-facing contract; the DB
    CHECK is a last-line bypass guard that should never fire from an
    API-driven write. If the CHECK DOES fire, the resulting
    :class:`~sqlalchemy.exc.IntegrityError` surfaces as a generic 409
    via :func:`~daymark_api.core.errors.integrity_error_handler` — it
    means something bypassed the validator (raw SQL, a bad migration,
    etc.) and the operator should investigate.

    The router is additionally responsible for:

    * Verifying the **type match** between the payload's value column
      and the target :class:`TemplateItem.type` (e.g. a checkbox item
      can only accept ``value_bool``); mismatch returns 422.
    * Normalizing ``value_text == ""`` to NULL before the DB write per
      spec R3.

    Attributes:
        value_bool: Set for checkbox items. Nullable.
        value_text: Set for text items. Nullable. Empty string is
            normalized to NULL at the router layer.
        value_number: Set for number items. Nullable. Arbitrary-
            precision :class:`~decimal.Decimal` to avoid float
            surprises in future aggregations.
    """

    value_bool: bool | None = None
    value_text: str | None = None
    value_number: Decimal | None = None

    @model_validator(mode="after")
    def _exactly_one_value(self) -> ItemResultUpsertRequest:
        """Reject payloads with zero or two-or-more non-null value columns.

        Implements ADR-021 at the wire boundary. Counts non-null
        occurrences among the three ``value_*`` fields and raises a
        :class:`ValueError` (translated by FastAPI into a 422) when
        the count is anything other than 1.

        Returns:
            ``self`` on success so Pydantic chains the validator cleanly.

        Raises:
            ValueError: When zero, two, or all three value fields are
                set. Message names the offense (count) so the frontend
                can surface a clear inline error.
        """

        present = [
            v is not None
            for v in (self.value_bool, self.value_text, self.value_number)
        ]
        count = sum(present)
        if count != 1:
            raise ValueError(
                "Exactly one of value_bool, value_text, or value_number "
                f"must be provided (got {count}).",
            )
        return self


__all__ = [
    "ItemResultRead",
    "ItemResultUpsertRequest",
    "PageInstanceCreate",
    "PageInstanceRead",
]
