"""Pydantic schemas for the ``api/pages`` domain (M4 + post-M7 polish).

This module pins the wire shape of every request and response the
``/api/v1/challenges/{id}/pages`` and ``/api/v1/pages/{id}`` routers
emit, plus the nested ``PUT /pages/{id}/items/{template_item_id}``
item-result upsert endpoint.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** the
item-result wire shape carries a single ``value_bool`` field — the
former ``value_text`` / ``value_number`` columns and the
exactly-one-of validator have been dropped. Migration 0006 removed
the underlying columns and the
``ck_item_results_exactly_one_value`` CHECK. See
``docs/DB_SCHEMA.md`` for the schema-level history.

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
  endpoint. Carries a single ``value_bool`` field per the
  checkbox-only invariant. ``source`` is NOT accepted from the wire
  — the router hardcodes ``source='manual'`` because M4 has no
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

* **``pdf_file_path`` / ``qr_payload`` are populated by render**
  (M5 / M6). Declared nullable in :class:`PageInstanceRead` so a
  never-rendered page still serializes cleanly.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from daymark_api.schemas.common import (
    ItemResultSource,
    ReadModel,
    StrictModel,
)


# Closed set of PDF design variants — mirrors the DB CHECK constraint
# ``ck_templates_pdf_variant`` and the ``daymark_pdf_engine.PDF_VARIANTS``
# constant the renderer dispatches on. Repeated here as a Literal so the
# OpenAPI schema emits a clean enum on the wire (instead of an opaque
# imported alias). If a fourth variant ever ships, all three places update
# in lockstep — the migration test catches drift.
PdfVariant = Literal["default", "corporate", "elegant"]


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

    Carries a single checkbox value column (``value_bool``) per the
    checkbox-only invariant — the polymorphic ``value_text`` /
    ``value_number`` legs are gone (migration 0006 / ADR-039
    promoted).

    Attributes:
        id: UUIDv7 primary key.
        template_item_id: FK to the :class:`TemplateItem` whose cell
            this result fills.
        source: ``cv`` / ``ocr`` / ``manual``. Hardcoded to
            ``'manual'`` on every M4+ wire write (no CV/OCR path
            yet on the human-driven upsert endpoint; the M7 scan
            pipeline writes ``'cv'`` directly).
        value_bool: The checkbox value. Always non-null after the
            checkbox-only polish.
        created_at: Timezone-aware creation timestamp.
    """

    id: UUID
    template_item_id: UUID
    source: ItemResultSource
    value_bool: bool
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
        qr_payload: JSONB blob encoded into the page's QR code; null
            until the M6 render endpoint populates it.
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


class PageAutoGenerateRequest(StrictModel):
    """Request body for ``POST /api/v1/challenges/{challenge_id}/pages/auto-generate``.

    Auto-generates the next ``count`` pages for the challenge, starting
    from the FIRST missing day in ``1..challenge.total_days``. The
    server walks the existing ``(challenge_id, challenge_day)`` set,
    finds the smallest gap, and bulk-INSERTs that day plus the next
    ``count - 1`` non-existing days (skipping any day that already
    exists silently). Generation stops at ``challenge.total_days`` —
    a request that would overflow simply produces fewer pages.

    The bulk endpoint is intentionally count-only: clients do not
    pick the start day, do not provide ``display_date``, and do not
    pick a template. The server derives:

    * ``iso_date`` from ``challenge.start_date + (challenge_day - 1)``
      days (matches the natural calendar walk).
    * ``display_date`` from the ISO date verbatim (the M11 follow-up
      is to render that token via the frontend formatter so the
      server keeps owning a stable, machine-readable string).
    * ``template_id`` is the challenge's most-recent already-created
      page's template, or — if no pages exist yet — the user's
      first/only template (cross-user templates are ignored). A
      challenge that cannot resolve a template returns 422.

    Idempotency: the ``uq_page_instances_challenge_day`` UNIQUE
    constraint already enforces "no two pages for the same day"; the
    handler additionally skips already-present days inside the
    transaction so a retry with the same body never creates
    duplicates.

    Attributes:
        count: Number of pages to create. Must satisfy ``1 <= count
            <= 120``. Counts beyond the challenge length are clipped
            on the server side; counts below 1 / above 120 trip 422.
    """

    count: int = Field(..., ge=1, le=120)


class PageAutoGenerateResponse(ReadModel):
    """Response body for ``POST /challenges/{id}/pages/auto-generate``.

    Reports the bulk-create outcome. ``created_count`` is the number
    of new rows actually INSERTed; ``skipped_count`` is the number of
    days the walker visited that were already present (silently
    skipped per idempotency contract). ``first_created_day`` /
    ``last_created_day`` are ``None`` when ``created_count == 0`` —
    e.g. the challenge is already full or every day in the requested
    window already existed.

    Attributes:
        created_count: Pages newly inserted by this call.
        skipped_count: Pages the walker visited but did not insert
            because they already existed (silently skipped).
        first_created_day: 1-based ``challenge_day`` of the first new
            page, or ``None`` when ``created_count == 0``.
        last_created_day: 1-based ``challenge_day`` of the last new
            page, or ``None`` when ``created_count == 0``.
    """

    created_count: int
    skipped_count: int
    first_created_day: int | None = None
    last_created_day: int | None = None


class PageRenderRequest(StrictModel):
    """Optional body for ``POST /api/v1/pages/{page_id}/render``.

    The render endpoint is callable with NO BODY (legacy contract — the
    M5 frontend POSTs without a body and the variant falls back to
    ``template.pdf_variant``). Clients that want to override the variant
    for a single render pass ``{"pdf_variant": "corporate"}``; the router
    then ALSO persists the chosen variant onto the template row so the
    next render remembers it (turning ``template.pdf_variant`` into a
    "last-used" preference instead of a "form-set" choice).

    ``StrictModel`` (``extra='forbid'``) keeps a forged ``user_id`` /
    ``challenge_id`` from sneaking into the render path the same way it
    does on every other write endpoint.

    Attributes:
        pdf_variant: Closed-set variant to render with. Optional —
            ``None`` falls back to the template's persisted variant.
            Validated by the Literal type at the wire (anything outside
            ``{default, corporate, elegant}`` returns 422).
    """

    pdf_variant: PdfVariant | None = None


class ItemResultUpsertRequest(StrictModel):
    """Request body for ``PUT /api/v1/pages/{page_id}/items/{template_item_id}``.

    Carries a single checkbox value (``value_bool``) per the
    checkbox-only invariant. Earlier shapes had a polymorphic
    ``(value_bool, value_text, value_number)`` triple plus an
    ``exactly-one-of`` validator; both are gone after the post-M7
    polish (migration 0006 / ADR-039 promoted).

    ``source`` is NOT on the wire: the router hardcodes
    ``source='manual'`` because there is no automated ingestion path
    on the human upsert endpoint (proposal NG3). A client attempting
    to pass ``source`` in the body triggers 422 via
    ``StrictModel.extra='forbid'``.

    Attributes:
        value_bool: The checkbox value to write. Required (non-null)
            so the DB-level ``value_bool NOT NULL`` invariant cannot
            be violated by an empty payload.
    """

    value_bool: bool


__all__ = [
    "ItemResultRead",
    "ItemResultUpsertRequest",
    "PageAutoGenerateRequest",
    "PageAutoGenerateResponse",
    "PageInstanceCreate",
    "PageInstanceRead",
    "PageRenderRequest",
    "PdfVariant",
]
