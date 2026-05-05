"""HTTP handlers for the ``api/pages`` domain (M4 + post-M7 polish).

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** the
upsert endpoint, the renderer plumbing, and the ROI emission step all
treat every template item as a checkbox. The previous ``type``-based
dispatch on the upsert (``checkbox`` / ``text`` / ``number``) is gone;
the renderer plumbing dropped its ``type`` discriminator field; the
ROI emission no longer filters by type because the input list is
already 100% checkboxes. See ``docs/DB_SCHEMA.md`` and the
``polish-checkbox-only`` archive for the rationale.

Exposes the full CRUD surface for
:class:`~daymark_api.models.page_instance.PageInstance` plus the nested
item-result upsert endpoint (ADR-022 — single router file for both
concerns because ``item_results`` has no standalone list/get surface in
M4; every route is either under ``/challenges/{id}/pages`` or
``/pages/{id}``):

* ``GET    /api/v1/challenges/{challenge_id}/pages``                          — list pages for a challenge
* ``POST   /api/v1/challenges/{challenge_id}/pages``                          — create page (lazy)
* ``GET    /api/v1/pages/{page_id}``                                          — detail with eager-loaded items
* ``DELETE /api/v1/pages/{page_id}``                                          — hard delete + CASCADE item_results
* ``PUT    /api/v1/pages/{page_id}/items/{template_item_id}``                 — upsert item_result

Invariants every handler enforces:

1. **User-scoping via JOIN.** Every query routes through
   :func:`daymark_api.core.repo.page_scoped_select` (ADR-020), which
   pins ``WHERE challenges.user_id = :user_id`` on the SQL. Cross-user
   access always returns 404 — we never leak existence by responding
   403. :class:`~daymark_api.models.page_instance.PageInstance` has no
   direct ``user_id`` column; ownership is transitive through the
   parent :class:`~daymark_api.models.challenge.Challenge`.

2. **Auth-derived ownership.** The authenticated
   :class:`~daymark_api.models.user.User` comes from the
   :func:`daymark_api.core.auth.get_current_user` dependency. Request
   schemas do not declare ``user_id`` / ``challenge_id`` (both derived
   from context) and inherit ``extra="forbid"`` from
   :class:`~daymark_api.schemas.common.StrictModel`, so a client
   attempting to forge either gets 422.

3. **Template ownership check.** POST requires a ``template_id`` in
   the body because :class:`Challenge` has no ``template_id`` column.
   The router loads the template via :func:`user_scoped_select` so a
   cross-user or unknown ``template_id`` returns 404. This is the
   moment the ``template_version`` snapshot is taken — once the page
   exists, ``template_version`` is pinned regardless of later template
   edits, preserving reproducibility per ADR-010.

4. **Checkbox-only item_result value (post-M7 polish).** The Pydantic
   :class:`~daymark_api.schemas.pages.ItemResultUpsertRequest`
   declares a single required ``value_bool`` field — Pydantic's
   standard "field required" validator catches missing payloads at
   the wire (422). Migration 0006 dropped the polymorphic
   ``value_text`` / ``value_number`` legs and the
   ``ck_item_results_exactly_one_value`` CHECK that enforced the
   former exactly-one-of contract. There is no longer a type-mismatch
   surface.

5. **``source='manual'`` hardcoded.** M4 has no CV/OCR ingestion path
   (proposal NG3). The router pins ``source='manual'`` on every
   INSERT / UPDATE and the wire schema rejects any attempt to set it
   from the body.

6. **CASCADE on page delete.** Migration 0002 flipped the
   ``item_results.page_instance_id`` FK from ``RESTRICT`` to
   ``CASCADE``, so a ``DELETE /pages/{id}`` transparently cleans up
   every child result in the same round-trip. The ORM relationship
   carries ``cascade="all, delete-orphan"`` + ``passive_deletes=True``
   so in-memory sessions stay consistent with the DB behavior.

7. **UNIQUE (challenge_id, challenge_day).** Migration 0002 adds
   ``uq_page_instances_challenge_day``; concurrent POSTs for the same
   day surface as :class:`~sqlalchemy.exc.IntegrityError`, which the
   router catches and maps to 409 with a specific, actionable
   ``detail``. The shared integrity handler in
   :mod:`daymark_api.core.errors` is the fallback if the pre-check /
   scoped catch ever misses.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from uuid import UUID

from daymark_pdf_engine import (
    PDF_VARIANTS,
    PdfVariant,
    RenderItem,
    RoiInputItem,
    build_context,
    build_qr_payload,
    compute_roi_map,
    encode_qr_png,
    html_to_pdf_bytes,
    qr_data_uri,
    render_html,
    render_page_to_path,
)
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import ConflictError, DomainError, NotFoundError
from daymark_api.core.repo import page_scoped_select, user_scoped_select
from daymark_api.date_format import format_page_date_title
from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User
from daymark_api.schemas.pages import (
    ItemResultRead,
    ItemResultUpsertRequest,
    PageAutoGenerateRequest,
    PageAutoGenerateResponse,
    PageInstanceCreate,
    PageInstanceRead,
    PageRenderRequest,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# PDF render/download (M5) — module-level config
# ---------------------------------------------------------------------------

# Directory that holds every rendered PDF. Declared as a module-level
# constant so tests can monkeypatch
# ``daymark_api.routers.pages.PDF_ROOT`` to a ``tmp_path`` per test run
# without touching the shared ``/app/data/pdfs/`` bind-mount.
#
# Env override (``DAYMARK_PDF_ROOT``) exists for the rare case where a
# non-standard layout is deployed; the default matches the compose
# bind-mount (``../../data:/app/data``) so no extra config is needed in
# the default dev stack.
PDF_ROOT: Path = Path(os.environ.get("DAYMARK_PDF_ROOT", "/app/data/pdfs"))


class RenderError(DomainError):
    """Rendering pipeline failed (HTTP 500).

    Raised by the render endpoint when the pdf_engine pipeline
    (``build_context`` → ``render_html`` → ``html_to_pdf_bytes`` →
    atomic write) raises, OR when the DB commit after a successful
    write fails. The ``DomainError`` base handler serializes this to
    the uniform ``{"detail": "Rendering failed"}`` body — no
    traceback, no filesystem path leaked (spec
    path-traversal-safety-b).
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "Rendering failed"

# Two routers because the URL layout is split: challenge-nested routes
# live under /challenges/{id}/pages, while detail / item-result routes
# live under /pages/{id}. FastAPI's include_router call in main.py
# mounts both under /api/v1 behind the shared ``pages`` tag so they
# appear together in Swagger UI.
challenges_pages_router = APIRouter(
    prefix="/challenges",
    tags=["pages"],
)
pages_router = APIRouter(prefix="/pages", tags=["pages"])


# ---------------------------------------------------------------------------
# Challenge-nested routes
# ---------------------------------------------------------------------------


@challenges_pages_router.get(
    "/{challenge_id}/pages",
    response_model=list[PageInstanceRead],
    summary="List pages for a challenge (user-scoped)",
)
async def list_challenge_pages(
    challenge_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[PageInstanceRead]:
    """Return every page belonging to ``challenge_id`` for the current user.

    Spec R1: ordered by ``challenge_day ASC`` with an ``id.desc()``
    tiebreak so rows created in the same microsecond — or rows without
    a ``challenge_day`` populated — keep a stable order. UUIDv7 ids
    are time-ordered so the tiebreak is a sensible "newest-first"
    proxy within a day.

    Cross-user ``challenge_id`` returns 404 (not an empty 200) because
    the challenge itself is not visible — spec R3 on cross-user
    guardrails.

    Parameters:
        challenge_id: UUIDv7 of the parent challenge (path param).
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped :class:`AsyncSession`.

    Returns:
        A list of :class:`PageInstanceRead` — empty when the challenge
        has no pages yet. Each row carries its eager-loaded
        ``item_results`` ordered by template item position.
    """

    await _fetch_challenge_or_404(session, current_user, challenge_id)

    stmt = (
        page_scoped_select(PageInstance, current_user)
        .where(PageInstance.challenge_id == challenge_id)
        .options(selectinload(PageInstance.item_results))
        .order_by(PageInstance.challenge_day.asc(), PageInstance.id.desc())
    )
    result = await session.execute(stmt)
    pages = result.scalars().unique().all()
    return [PageInstanceRead.model_validate(page) for page in pages]


@challenges_pages_router.post(
    "/{challenge_id}/pages",
    response_model=PageInstanceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a page for a challenge (lazy; snapshots template_version)",
)
async def create_challenge_page(
    challenge_id: UUID,
    payload: PageInstanceCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PageInstanceRead:
    """Create a new :class:`PageInstance` for ``challenge_id``.

    Behavior:

    * Resolves the parent challenge via
      :func:`_fetch_challenge_or_404` so a cross-user / missing
      ``challenge_id`` returns 404 before any page-level work.
    * Resolves the template via :func:`user_scoped_select` so a
      cross-user / missing ``template_id`` in the body also returns
      404. This is the moment the ``template_version`` snapshot is
      taken — pinning ``template.version`` into the page's
      ``template_version`` column per ADR-010.
    * Validates ``payload.challenge_day <= challenge.total_days``; a
      day beyond the challenge's length is a 422 (spec R2). Lower
      bound ``>= 1`` is covered by the schema's ``ge=1``.
    * Snapshots ``challenge.total_days`` into the page's
      ``challenge_total`` column for rendering denormalization.
    * Catches :class:`~sqlalchemy.exc.IntegrityError` from the unique
      constraint ``uq_page_instances_challenge_day`` and maps it to
      409 with a specific detail (so the frontend can surface "Page
      already exists for this day" directly instead of the generic
      "Database constraint violated" from the shared handler).

    M4 rules per proposal NG1 / NG2: ``pdf_file_path`` and
    ``qr_payload`` are NULL — the PDF renderer (M5) and QR encoder
    (M6) haven't shipped yet.

    Parameters:
        challenge_id: UUIDv7 of the parent challenge (path param).
        payload: Validated :class:`PageInstanceCreate` body.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The newly-inserted page as :class:`PageInstanceRead` with an
        empty ``item_results`` list.

    Raises:
        NotFoundError: When the challenge or the template is not owned
            by the current user.
        HTTPException: 422 when ``challenge_day`` exceeds
            ``challenge.total_days``.
        ConflictError: 409 when a page for ``(challenge_id,
            challenge_day)`` already exists.
    """

    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)

    if payload.challenge_day > challenge.total_days:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"challenge_day={payload.challenge_day} exceeds "
                f"challenge.total_days={challenge.total_days}"
            ),
        )

    template = await _fetch_template_or_404(session, current_user, payload.template_id)

    # Pre-check the UNIQUE (challenge_id, challenge_day) invariant so
    # the 409 response carries a specific, actionable ``detail``. The
    # DB-level ``uq_page_instances_challenge_day`` constraint is still
    # the source of truth — a race where two concurrent POSTs both
    # pass this pre-check would surface as IntegrityError and get
    # mapped to a generic 409 by the shared handler in
    # :mod:`daymark_api.core.errors`. The pre-check is a UX optimization,
    # not the enforcement mechanism — same pattern as
    # ``delete_challenge``'s RESTRICT pre-check.
    existing_stmt = page_scoped_select(PageInstance, current_user).where(
        PageInstance.challenge_id == challenge.id,
        PageInstance.challenge_day == payload.challenge_day,
    )
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(
            "Page already exists for this day "
            f"(challenge_id={challenge.id}, challenge_day={payload.challenge_day})",
        )

    page = PageInstance(
        template_id=template.id,
        template_version=template.version,
        challenge_id=challenge.id,
        challenge_day=payload.challenge_day,
        challenge_total=challenge.total_days,
        display_date=payload.display_date,
        iso_date=payload.iso_date,
        qr_payload=None,
        pdf_file_path=None,
    )
    session.add(page)
    await session.commit()

    # Refresh so the eager-loaded item_results relationship is populated
    # (empty list for a freshly-created row). Without this the
    # PageInstanceRead.model_validate call would trigger a lazy load that
    # fails after commit even with expire_on_commit=False.
    await session.refresh(page, attribute_names=["item_results"])
    return PageInstanceRead.model_validate(page)


# ---------------------------------------------------------------------------
# Bulk auto-generate (post-M10 follow-up)
# ---------------------------------------------------------------------------


@challenges_pages_router.post(
    "/{challenge_id}/pages/auto-generate",
    response_model=PageAutoGenerateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bulk-create the next N missing pages for a challenge",
)
async def auto_generate_challenge_pages(
    challenge_id: UUID,
    payload: PageAutoGenerateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PageAutoGenerateResponse:
    """Walk ``1..total_days``, find the first gap, and bulk-create ``count`` pages.

    Behavior:

    * Loads every existing ``challenge_day`` for the challenge in a
      single SELECT (set lookup is O(1) thereafter).
    * Walks ``day=1..total_days`` to find the smallest missing day.
      Starting there, INSERTs up to ``count`` new pages, skipping any
      already-present day silently and stopping when ``day >
      total_days``. The walk takes ``count + skipped_count`` steps in
      the worst case, capped at ``total_days``.
    * Each new page's ``iso_date`` is computed as
      ``challenge.start_date + (challenge_day - 1)`` days; its
      ``display_date`` is the ISO string verbatim (the same shape the
      M11 follow-up renders via the frontend formatter — backend
      stays stable).
    * ``template_id`` is resolved from the challenge's most-recently
      created page's template; if the challenge has no pages yet,
      we fall back to the user's only template (a user with multiple
      templates and an empty challenge gets 422 with a hint to create
      the first page manually so the bulk endpoint can pick up the
      pinned template).
    * Idempotency: a retry with the same body never creates
      duplicates — the day uniqueness constraint
      (``uq_page_instances_challenge_day``) plus the in-walk skip
      check both enforce it. The whole operation runs in the
      request-scoped session's transaction so a partial failure
      rolls back cleanly.

    Parameters:
        challenge_id: UUIDv7 of the parent challenge (path param).
        payload: Validated :class:`PageAutoGenerateRequest` body
            (``count`` only, 1..120 inclusive).
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        :class:`PageAutoGenerateResponse` with the created/skipped
        counts plus the first/last new ``challenge_day`` (or
        ``None`` when nothing was inserted).

    Raises:
        NotFoundError: 404 when the challenge is not owned by the
            current user.
        HTTPException: 422 when the challenge has zero ``total_days``
            or the bulk endpoint cannot resolve a template
            (challenge with no prior pages and the user has zero or
            multiple templates).
    """

    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)

    if challenge.total_days <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="challenge.total_days must be > 0 to auto-generate pages",
        )

    # Existing days — single SELECT, set membership lookups O(1).
    existing_days_stmt = (
        page_scoped_select(PageInstance, current_user)
        .where(PageInstance.challenge_id == challenge.id)
        .with_only_columns(PageInstance.challenge_day)
    )
    existing_days_rows = (await session.execute(existing_days_stmt)).all()
    existing_days: set[int] = {
        row[0] for row in existing_days_rows if row[0] is not None
    }

    # Resolve which template the new pages should reference. Prefer
    # the most recently created page's template (the one the user
    # has been actively using). If no prior pages exist, fall back
    # to the user's only template; an ambiguous fallback (zero or
    # multiple templates) is surfaced as 422 so the client can
    # prompt the user to create the first page through the regular
    # single-create dialog (which already asks for template_id).
    template_id_resolved = await _resolve_bulk_template_id(
        session, current_user, challenge.id,
    )
    if template_id_resolved is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Cannot resolve a default template for bulk page creation. "
                "Create the first page manually so the template gets pinned, "
                "then retry auto-generate."
            ),
        )
    template = await _fetch_template_or_404(session, current_user, template_id_resolved)

    # Walk 1..total_days, find the first missing day, then create
    # `count` pages skipping already-present days.
    total_days = challenge.total_days
    requested = payload.count
    created_pages: list[PageInstance] = []
    skipped_count = 0
    day = 1
    while day <= total_days and len(created_pages) < requested:
        if day in existing_days:
            # Only count "skips" once we've started filling — the
            # leading present prefix isn't a skip, it's the offset
            # to the first gap. We still increment ``day`` regardless.
            if created_pages:
                skipped_count += 1
            day += 1
            continue
        iso_date = challenge.start_date + timedelta(days=day - 1)
        page = PageInstance(
            template_id=template.id,
            template_version=template.version,
            challenge_id=challenge.id,
            challenge_day=day,
            challenge_total=total_days,
            display_date=iso_date.isoformat(),
            iso_date=iso_date,
            qr_payload=None,
            pdf_file_path=None,
        )
        session.add(page)
        created_pages.append(page)
        existing_days.add(day)
        day += 1

    await session.commit()

    if not created_pages:
        return PageAutoGenerateResponse(
            created_count=0,
            skipped_count=skipped_count,
            first_created_day=None,
            last_created_day=None,
        )

    # ``challenge_day`` is set on every new row above; the walker
    # inserts strictly increasing days so first/last come from the
    # ends of the list directly.
    first_day = created_pages[0].challenge_day
    last_day = created_pages[-1].challenge_day
    assert first_day is not None and last_day is not None

    return PageAutoGenerateResponse(
        created_count=len(created_pages),
        skipped_count=skipped_count,
        first_created_day=first_day,
        last_created_day=last_day,
    )


# ---------------------------------------------------------------------------
# Page-id routes
# ---------------------------------------------------------------------------


@pages_router.get(
    "/{page_id}",
    response_model=PageInstanceRead,
    summary="Get a single page with its item_results",
)
async def get_page(
    page_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PageInstanceRead:
    """Return the page identified by ``page_id`` with its item_results.

    Cross-user access returns 404 — :func:`page_scoped_select` pins
    the user filter via the ``challenges`` JOIN, so a row belonging
    to another user is invisible.

    ``item_results`` is eager-loaded via ``selectinload`` so the
    response body carries the full array without a subsequent lazy
    load. The order of the returned array follows the
    :class:`TemplateItem.position_index` of each result's parent
    item — M4 clients render cells in that order, matching the printed
    page.

    Parameters:
        page_id: UUIDv7 of the page to fetch.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session.

    Returns:
        :class:`PageInstanceRead` with eager-loaded ``item_results``.

    Raises:
        NotFoundError: When no page with that ID is reachable through
            the current user's challenges.
    """

    page = await _fetch_page_or_404(session, current_user, page_id)
    return PageInstanceRead.model_validate(page)


@pages_router.delete(
    "/{page_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hard-delete a page (CASCADE wipes item_results)",
)
async def delete_page(
    page_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Hard-delete the page; its item_results are CASCADE-deleted.

    Migration 0002 flipped the ``item_results.page_instance_id`` FK
    from ``RESTRICT`` to ``CASCADE``, so a single DELETE against
    ``page_instances`` transparently removes every child row in the
    same round-trip. The ORM relationship on
    :class:`PageInstance.item_results` carries ``cascade="all,
    delete-orphan"`` + ``passive_deletes=True`` so in-memory sessions
    mirror the DB cascade.

    Cross-user access returns 404 (same existence-non-leak rule as
    GET detail).

    Parameters:
        page_id: UUIDv7 of the page to delete.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        Empty :class:`Response` with status 204.

    Raises:
        NotFoundError: When the page is not reachable through the
            current user's challenges.
    """

    page = await _fetch_page_or_404(session, current_user, page_id)
    had_pdf = page.pdf_file_path is not None
    # Capture the id before the ORM row goes away — ``page.id`` is safe
    # to read post-commit because ``expire_on_commit=False`` is set on
    # :class:`AsyncSessionLocal`, but the defensive copy keeps this
    # handler independent of that global tuning.
    page_id_value = page.id

    await session.delete(page)
    await session.commit()

    if had_pdf:
        _unlink_pdf_best_effort(page_id_value)

    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Render + download endpoints (M5)
# ---------------------------------------------------------------------------


@pages_router.post(
    "/{page_id}/render",
    response_model=PageInstanceRead,
    summary="Render the page to a PDF on disk (idempotent)",
)
async def render_page(
    page_id: UUID,
    body: PageRenderRequest = Body(default_factory=PageRenderRequest),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PageInstanceRead:
    """Render ``page_id`` to ``{PDF_ROOT}/{page_id}.pdf`` and update the row.

    Invariants enforced here:

    1. **User-scoping.** The page is resolved through
       :func:`page_scoped_select` so cross-user / unknown ``page_id``
       returns 404 (spec cross-user-guardrails-a).
    2. **Idempotent overwrite.** Re-posting on an already-rendered
       page overwrites the file atomically (ADR-027: temp-then-rename
       inside ``render_page_to_path``) and bumps ``rendered_at``. The
       wire response is always 200, never 409 — idempotent writes are
       the whole point of the render endpoint (spec
       api-render-endpoint-a, ``Idempotent overwrite on re-render``).
    3. **Never-orphan.** If the renderer raises, the pdf_engine's
       ``io.py`` unlinks its temp file before re-raising. We then
       surface ``RenderError`` (500) without touching ``pdf_file_path``
       or ``rendered_at`` (spec file-lifecycle-b). If the DB commit
       after the write fails, we best-effort unlink the final file
       before re-raising — the row stays consistent with disk.
    4. **Template-current rendering.** Per ADR-025 the pinned
       ``template_version`` does NOT mutate on re-render, but the items
       fed to the template come from the current live
       :class:`TemplateItem` rows (filtered by ``is_active=True`` and
       sorted by ``position_index``). This is the "render from
       current" debt flagged in the design — acceptable for v1, will
       be revisited when template snapshots ship.

    Parameters:
        page_id: UUIDv7 of the page to render.
        body: Optional :class:`PageRenderRequest`. The picker modal
            sends ``{"pdf_variant": <chosen>}`` on every render. The
            chosen variant is persisted onto ``template.pdf_variant``
            so the picker opens highlighted on the previous choice next
            time. Empty body falls back to ``template.pdf_variant``.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped :class:`AsyncSession`; committed on
            success.

    M6 additions (ADR-032): the router also builds the QR payload via
    :func:`daymark_pdf_engine.build_qr_payload`, encodes the PNG with
    :func:`daymark_pdf_engine.encode_qr_png`, and threads the data URI
    into the renderer. On render success, ``page.qr_payload`` is
    persisted alongside ``pdf_file_path`` and ``rendered_at`` in the
    same transaction — all three columns move together or none do.

    Returns:
        The updated :class:`PageInstanceRead` with ``pdf_file_path``,
        ``rendered_at`` and ``qr_payload`` all non-null.

    Raises:
        NotFoundError: 404 when the page or its template is missing /
            owned by another user.
        RenderError: 500 when the renderer itself fails OR the post-
            write DB commit fails. The file on disk is cleaned up
            before the exception bubbles out (never-orphan). On
            failure, ``page.qr_payload`` is NOT mutated — the column
            stays at its prior value (null on fresh pages, or the
            previously-persisted payload on a re-render failure).
    """

    page = await _fetch_page_or_404(session, current_user, page_id)
    template = await _fetch_template_for_render(session, current_user, page.template_id)

    # Variant resolution (Phase 4 / picker rework). Order of precedence:
    #   1. Explicit body override (the picker modal sends this every render)
    #   2. Template's persisted ``pdf_variant`` (last-used preference)
    #   3. Hardcoded ``"default"`` (paranoia — server_default 'default' on
    #      the column means this branch is unreachable in practice)
    #
    # The chosen variant is also written back onto ``template.pdf_variant``
    # AFTER the render commits (further down) so the picker opens
    # highlighted on the user's last choice next time. This turns the
    # column into a "remembered preference" rather than a "form-set"
    # value, which is what the new UX needs.
    chosen_variant = body.pdf_variant or template.pdf_variant or "default"

    # Per-item weekdays filter (post-M10 follow-up). The bitmask
    # convention is bit 0 = Monday … bit 6 = Sunday, which matches
    # ``datetime.date.weekday()`` directly — so a single shift
    # produces the bit to AND-test against the item's mask.
    # ``page.iso_date`` is the page's calendar date (NOT today's
    # date) so a re-render of an old page still uses the original
    # weekday — the filter is consistent with the printed page.
    # Items with the legacy default ``127`` (all bits set) match
    # every weekday by construction, so existing rows render exactly
    # the same as before this change.
    weekday_bit = 1 << page.iso_date.weekday()
    render_items = [
        RenderItem(
            label=item.label,
            position_index=item.position_index,
        )
        for item in template.items
        if item.is_active and (item.weekdays_mask & weekday_bit) != 0
    ]

    # M6 / ADR-032 — router owns QR orchestration. Build the payload,
    # encode the PNG, and derive the data URI BEFORE calling the
    # renderer so an invalid payload fails fast without a doomed
    # WeasyPrint invocation. The renderer stays DB-unaware (ADR-026);
    # it receives only the ``qr_data_uri`` string through the
    # ``build_context`` kwargs.
    qr_payload = build_qr_payload(
        page_id=page.id,
        challenge_day=page.challenge_day,
    )
    qr_png = encode_qr_png(qr_payload)
    data_uri = qr_data_uri(qr_png)

    try:
        # Phase 4 (3 PDF variants): the template carries a closed-set
        # ``pdf_variant`` column the renderer reads to pick decorative
        # CSS. Variants share the same LAYOUT, so this is a pure
        # decorative dispatch — no other render kwargs change. The DB
        # CHECK constraint ``ck_templates_pdf_variant`` keeps the
        # column inside the closed set, and the renderer also runtime-
        # validates against ``PDF_VARIANTS`` (defense in depth).
        final_path = render_page_to_path(
            page_id=page.id,
            pdf_root=PDF_ROOT,
            variant=chosen_variant,  # type: ignore[arg-type]
            template_title=template.title,
            template_subtitle=template.subtitle,
            template_language=template.language,
            paper_size=template.paper_size,
            items=render_items,
            challenge_day=page.challenge_day,
            challenge_total=page.challenge_total,
            iso_date=page.iso_date,
            display_date=format_page_date_title(page.iso_date),
            qr_data_uri=data_uri,
        )
    except Exception as exc:  # noqa: BLE001 — renderer exposes no typed base
        # pdf_engine.io.render_page_to_path already best-effort unlinks
        # its temp file; we just surface a 500 with the uniform body.
        # ``page.qr_payload`` was NOT mutated before the call, so the
        # DB row stays at its prior value (null on fresh pages, or the
        # previously-persisted payload on a re-render failure). No
        # rollback needed for dirty state on the instance.
        logger.exception("PDF render failed for page_id=%s", page.id)
        raise RenderError() from exc

    # File is on disk. Now pin the DB columns. If this commit fails,
    # we're obligated to unlink the file so the filesystem doesn't
    # keep an orphan (spec file-lifecycle-b "DB update failure
    # unlinks file"). ``qr_payload`` is assigned here — after render
    # returns cleanly — so a renderer failure cannot leave a dirty
    # qr_payload on the session (risk #4 from the design).
    page.pdf_file_path = str(final_path)
    page.rendered_at = datetime.now(tz=timezone.utc)
    page.qr_payload = qr_payload

    # Persist the picker's choice back onto the template so the next
    # render opens the modal highlighted on this variant. Only mutate
    # when it actually changed — version-bumping triggers care about
    # *real* updates and we don't want a spurious version bump for a
    # no-op render. This intentionally lives ALONGSIDE the page mutation
    # so a single transaction covers both.
    if template.pdf_variant != chosen_variant:
        template.pdf_variant = chosen_variant

    # M7 / ADR-041 — ROI emission. After the file lands and BEFORE the
    # commit, compute per-checkbox bboxes and assign them onto the
    # active template items in the same transaction. The render is
    # already past its failure point (renderer raised → we're in the
    # except branch above), so an exception here means the layout
    # constants themselves are wrong — surface as RenderError(500)
    # and unlink the file.
    #
    # **Checkbox-only invariant (post-M7 polish):** every active item
    # is a checkbox, so we no longer pass a ``type`` field to
    # ``compute_roi_map`` and the function does not filter by type.
    # SQLAlchemy needs the assignment shape to be a fresh dict (not an
    # in-place mutation) for the JSONB column to flush — see ADR-041
    # "merge into existing dict" debate; we picked replacement for
    # forward simplicity.
    try:
        # ROI emission MUST mirror the render filter — an item that
        # was not rendered onto this page has no checkbox geometry to
        # report. We use the same ``weekdays_mask & weekday_bit`` test
        # the render comprehension above used, so every RoiInputItem
        # corresponds to an actually-printed cell on this page. Items
        # filtered out by weekday keep their previous ``roi_config``
        # value (the bbox from the last day they DID render); we
        # don't write a new value for an item that wasn't on this
        # page's PDF.
        roi_inputs = [
            RoiInputItem(
                template_item_id=item.id,
                position_index=item.position_index,
            )
            for item in template.items
            if item.is_active and (item.weekdays_mask & weekday_bit) != 0
        ]
        roi_map = compute_roi_map(items=roi_inputs, paper_size=template.paper_size)
        # Index the rendered items by id once so the inner loop is
        # O(1). Same filter as the comprehension that built
        # ``roi_inputs`` so the lookup never misses on a real bbox.
        items_by_id = {
            item.id: item
            for item in template.items
            if item.is_active and (item.weekdays_mask & weekday_bit) != 0
        }
        for tpl_item_id_str, bbox in roi_map.items():
            tpl_item = items_by_id.get(UUID(tpl_item_id_str))
            if tpl_item is None:
                # Defensive: the key came from compute_roi_map which
                # iterates the same list we just built, so this branch
                # should be unreachable. Log + skip rather than abort
                # the whole render — the row is still consistent.
                logger.warning(
                    "ROI map referenced unknown template_item_id=%s on page_id=%s",
                    tpl_item_id_str,
                    page.id,
                )
                continue
            # Replace, don't merge: the bbox is the entire payload
            # roi_config carries in M7 (ADR-041 last-write-wins). A
            # fresh dict assignment marks the JSONB column dirty
            # without needing flag_modified.
            tpl_item.roi_config = dict(bbox)
    except Exception as exc:  # noqa: BLE001 — the function only raises ValueError today
        logger.exception("ROI emission failed for page_id=%s", page.id)
        try:
            final_path.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "Failed to unlink %s after ROI failure", final_path,
                exc_info=True,
            )
        raise RenderError() from exc

    try:
        await session.commit()
    except SQLAlchemyError as exc:
        logger.exception("DB commit after render failed for page_id=%s", page.id)
        try:
            final_path.unlink(missing_ok=True)
        except OSError:
            # Best-effort — the 500 still needs to reach the client.
            logger.warning(
                "Failed to unlink %s after DB commit failure", final_path,
                exc_info=True,
            )
        raise RenderError() from exc

    await session.refresh(page, attribute_names=["item_results"])
    return PageInstanceRead.model_validate(page)


@pages_router.get(
    "/{page_id}/pdf",
    response_class=FileResponse,
    summary="Stream the rendered PDF inline (user-scoped)",
)
async def download_page_pdf(
    page_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    """Stream ``{PDF_ROOT}/{page_id}.pdf`` back to the caller.

    Contract:

    * The SQL lookup goes through :func:`page_scoped_select` — cross-
      user / unknown page returns 404 (spec
      cross-user-guardrails-a).
    * The filesystem path is always computed server-side as
      ``PDF_ROOT / f"{page_id}.pdf"``; the DB column ``pdf_file_path``
      is used ONLY as a boolean-flavored "has a PDF been rendered?"
      signal (ADR-026 / spec path-traversal-safety-b).
    * ``resolve()`` descendant check ensures a tampered
      ``pdf_file_path`` cannot coerce the handler into reading outside
      ``PDF_ROOT`` (spec path-traversal-safety-a).
    * ``Content-Disposition`` is explicitly set to ``inline`` so
      browsers preview the PDF in-tab instead of forcing an attachment
      download (ADR-029). Starlette's :class:`FileResponse` defaults to
      ``attachment`` when ``filename=`` is passed, so the header is
      set by hand here.

    Parameters:
        page_id: UUIDv7 of the page whose PDF to stream.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped :class:`AsyncSession`.

    Returns:
        A :class:`FileResponse` streaming ``application/pdf`` bytes
        with ``Content-Disposition: inline``.

    Raises:
        NotFoundError: 404 when the page is missing / cross-user,
            when the page has never been rendered (``pdf_file_path IS
            NULL``), or when the file is gone from disk.
    """

    page = await _fetch_page_or_404(session, current_user, page_id)

    if page.pdf_file_path is None:
        raise NotFoundError("PDF not rendered")

    expected = PDF_ROOT / f"{page.id}.pdf"
    # Path-traversal defense-in-depth. ``page.id`` is a UUID (no path
    # characters), so this should never fire — but the check costs
    # nothing and is the last line against a future regression that
    # starts feeding user input into the path (spec
    # path-traversal-safety-a / -b).
    expected_resolved = expected.resolve()
    root_resolved = PDF_ROOT.resolve()
    if (
        root_resolved not in expected_resolved.parents
        and expected_resolved != root_resolved
    ):
        raise NotFoundError("PDF not found")

    # Trigger a re-render in TWO situations:
    # 1. The file is gone from disk (manual delete, volume reset, WSL2
    #    docker-bind-mount-stale gotcha).
    # 2. The file IS on disk but was rendered BEFORE the latest layout
    #    change (``_LAYOUT_CHANGED_AT``), which means the user would
    #    download a stale PDF with the old geometry. Re-rendering once
    #    lazily is preferable to forcing them to click "Render" again.
    is_stale = (
        page.rendered_at is not None
        and page.rendered_at < _LAYOUT_CHANGED_AT
    )
    if (not expected.exists()) or is_stale:
        # Self-heal: re-render from the page's persisted data and write
        # the bytes back at the expected path, then fall through to the
        # FileResponse below. Log so operators can still investigate the
        # underlying cause (spec path-traversal-safety-b "Log but do
        # not leak absolute paths" — the path goes to logs only, never
        # the response).
        reason = "stale layout" if is_stale else "missing on disk"
        logger.warning(
            "PDF %s for page_id=%s path=%s — auto-rerendering",
            reason,
            page.id,
            expected,
        )

        template = await _fetch_template_for_render(
            session, current_user, page.template_id,
        )
        chosen_variant = cast(PdfVariant, template.pdf_variant or "default")

        weekday_bit = 1 << page.iso_date.weekday()
        render_items = [
            RenderItem(label=item.label, position_index=item.position_index)
            for item in template.items
            if item.is_active and (item.weekdays_mask & weekday_bit) != 0
        ]
        qr_payload = build_qr_payload(
            page_id=page.id,
            challenge_day=page.challenge_day,
        )
        qr_png = encode_qr_png(qr_payload)
        data_uri = qr_data_uri(qr_png)

        try:
            await asyncio.to_thread(
                render_page_to_path,
                page_id=page.id,
                pdf_root=PDF_ROOT,
                variant=chosen_variant,
                template_title=template.title,
                template_subtitle=template.subtitle,
                template_language=template.language,
                paper_size=template.paper_size,
                items=render_items,
                challenge_day=page.challenge_day,
                challenge_total=page.challenge_total,
                iso_date=page.iso_date,
                display_date=format_page_date_title(page.iso_date),
                qr_data_uri=data_uri,
            )
        except Exception as exc:  # noqa: BLE001 — renderer has no typed base
            logger.exception(
                "Auto-rerender failed for page_id=%s",
                page.id,
            )
            raise NotFoundError("PDF file missing on disk") from exc

    return FileResponse(
        path=expected,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{page.id}.pdf"'},
    )


# ---------------------------------------------------------------------------
# Bulk PDF bundle (M11 follow-up — "Download all" button)
# ---------------------------------------------------------------------------

# Bare-minimum slug for the Content-Disposition filename. We intentionally
# DO NOT lean on python-slugify here — the only goal is "ASCII-safe, no
# spaces, no header-quote-breaking characters". The regex strips anything
# that isn't ``[A-Za-z0-9_-]`` and collapses repeats, then trims hyphens
# off the ends so a leading/trailing space in the challenge name doesn't
# leak into the filename.
_FILENAME_FALLBACK = "challenge"


# Wall-clock cutoff for the latest renderer change. Any persisted PDF
# rendered BEFORE this timestamp is treated as stale; the download
# endpoint forces a one-time re-render so the user gets the latest
# output the next time they download — without forcing them to click
# "Render" again. Bumping this constant on any future renderer change
# (layout, ordering, content) triggers the same lazy migration for
# every stored page.
#
# Bumps so far:
#   2026-04-29 17:36 UTC — Path B scan-friendly redesign (commit d5248b3:
#     bigger checkboxes + cleaner rows).
#   2026-05-05 18:17 UTC — Template.items ordering fix: relationship now
#     carries order_by="TemplateItem.position_index" so the rendered
#     PDF matches the page-detail UI order (PDFs rendered before this
#     could appear shuffled).
_LAYOUT_CHANGED_AT = datetime(2026, 5, 5, 18, 17, 0, tzinfo=timezone.utc)


def _render_page_pdf_sync(
    page: PageInstance,
    template: Template,
    chosen_variant: PdfVariant,
) -> bytes:
    """Render one PageInstance to PDF bytes synchronously.

    Pure helper — does NOT touch the DB or the event loop. Designed to
    run inside ``asyncio.to_thread(...)`` so the FastAPI event loop
    stays responsive while WeasyPrint chews through the page.

    Mirrors the inline render block from ``POST /pages/{id}/render``:
    weekday-mask filter on items, QR build, build_context →
    render_html → html_to_pdf_bytes. NEVER mutates ``page`` or
    ``template`` and never persists ``pdf_file_path`` / ``rendered_at``
    — the bundle is ephemeral by spec, the user's chosen variant
    overrides the stored one without modifying anything.
    """

    weekday_bit = 1 << page.iso_date.weekday()
    render_items = [
        RenderItem(label=item.label, position_index=item.position_index)
        for item in template.items
        if item.is_active and (item.weekdays_mask & weekday_bit) != 0
    ]
    qr_payload = build_qr_payload(
        page_id=page.id,
        challenge_day=page.challenge_day,
    )
    qr_png = encode_qr_png(qr_payload)
    data_uri = qr_data_uri(qr_png)
    context = build_context(
        template_title=template.title,
        template_subtitle=template.subtitle,
        template_language=template.language,
        paper_size=template.paper_size,
        items=render_items,
        challenge_day=page.challenge_day,
        challenge_total=page.challenge_total,
        iso_date=page.iso_date,
        display_date=format_page_date_title(page.iso_date),
        qr_data_uri=data_uri,
    )
    html = render_html(context, variant=chosen_variant)
    return html_to_pdf_bytes(html, template.paper_size)


def _slugify_for_filename(name: str) -> str:
    """Return ``name`` reduced to a header-safe filename slug.

    Drops non-ASCII / non-alphanumeric characters, collapses internal
    runs of ``-``, and lowercases. Empty results fall back to a
    deterministic ``"challenge"`` so the ``Content-Disposition``
    header always carries a non-empty filename.
    """

    # ``NFKD`` would strip accents, but accented chars come from user
    # input we don't control — falling back to "drop non-ASCII" via the
    # regex below is simpler and equally good for a download filename.
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    if not cleaned:
        return _FILENAME_FALLBACK
    # Cap length so a 4KB challenge name doesn't blow up the header.
    return cleaned[:80]


@challenges_pages_router.get(
    "/{challenge_id}/pdf-bundle",
    summary="Stream a single PDF concatenating every page in the challenge.",
)
async def download_challenge_pdf_bundle(
    challenge_id: UUID,
    pdf_variant: str = Query(
        ...,
        description=(
            "Closed-set PDF design variant to render every page with. "
            "Accepts default | corporate | elegant; the choice OVERRIDES "
            "each template's persisted preference for this bundle (the "
            "render is ephemeral and does NOT persist anything)."
        ),
    ),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Render every page in ``challenge_id`` and stream a single concatenated PDF.

    M11 follow-up. The "Download all" button on the challenge pages page
    hits this endpoint with the variant the user picked in the same
    :class:`PdfVariantPickerDialog` modal that drives the single-page
    render flow.

    Behavior contract:

    1. **User-scoping.** :func:`_fetch_challenge_or_404` enforces
       cross-user 404 BEFORE we touch the renderer — no leaked render
       work for a challenge the caller can't see.
    2. **Variant validation.** ``pdf_variant`` is a Query param so the
       browser can hit this endpoint with a one-shot ``window.open``
       URL (no JSON body wiring needed). We runtime-check it against
       the closed :data:`PDF_VARIANTS` set; an unknown value returns
       422 to mirror the schema-level validator on the single-page
       render endpoint.
    3. **No-pages → 404.** A challenge with zero instantiated pages
       has nothing to bundle. Returning an empty PDF would surprise
       the user; surface a 404 with an actionable detail string the
       FE can map back to a toast.
    4. **In-memory render + concatenate.** Each page goes through the
       same ``build_context`` → ``render_html`` → ``html_to_pdf_bytes``
       chain the per-page render endpoint uses, but we DO NOT call
       :func:`render_page_to_path` because:
         (a) we don't want to touch ``PDF_ROOT`` or trample the per-page
             persisted file when the bundle uses a different variant,
         (b) bytes-only is cheaper for a 30/60/120-page bundle (no
             temp + rename + read-back), and
         (c) ``pypdf.PdfWriter.append`` accepts a ``BytesIO`` directly.
       The bundle is purely ephemeral — no DB column moves on the page
       row, ``rendered_at`` does NOT bump.
    5. **Streaming response.** ``StreamingResponse(BytesIO)`` lets
       Starlette stream the bytes back without copying. The
       ``Content-Disposition: attachment`` header forces the browser
       to save (vs. inline-preview, which is the single-page contract)
       — for a multi-page bundle, "save to disk" is the expected UX.

    Performance note: in-memory concatenation is bounded — 120 pages
    at ~30KB each is ~3.6MB, comfortably inside any reasonable HTTP
    response size. Adding chunked / streaming concatenation now would
    be premature.

    Parameters:
        challenge_id: UUIDv7 of the challenge to bundle.
        pdf_variant: Required Query param. Must be in
            :data:`PDF_VARIANTS`. Applied to EVERY page in the bundle.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped :class:`AsyncSession`. Read-only.

    Returns:
        :class:`StreamingResponse` with ``application/pdf`` and a
        ``Content-Disposition: attachment; filename="..."`` header
        derived from the challenge's slugified name.

    Raises:
        HTTPException: 422 when ``pdf_variant`` is not a valid variant.
        NotFoundError: 404 when the challenge is missing / cross-user,
            or has no instantiated pages.
        RenderError: 500 when any page render fails — the partial
            bundle bytes are discarded and the client gets the same
            uniform error shape the single-page render endpoint uses.
    """

    # 422: variant validation BEFORE we hit the DB. Use the canonical
    # tuple from pdf_engine so this endpoint never drifts from the
    # single-page render endpoint's accepted set.
    if pdf_variant not in PDF_VARIANTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"pdf_variant={pdf_variant!r} is not one of "
                f"{list(PDF_VARIANTS)}"
            ),
        )

    # 404: cross-user / missing challenge.
    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)

    # Load every page for the challenge, ordered by challenge_day ASC
    # (UUIDv7 desc tie-break for determinism — same convention as
    # ``list_challenge_pages``). Eager-load nothing else; we'll fetch
    # the templates next so a single SELECT IN covers them all instead
    # of N+1 lazy loads.
    pages_stmt = (
        page_scoped_select(PageInstance, current_user)
        .where(PageInstance.challenge_id == challenge_id)
        .order_by(PageInstance.challenge_day.asc(), PageInstance.id.desc())
    )
    pages_result = await session.execute(pages_stmt)
    pages = pages_result.scalars().unique().all()

    if not pages:
        # 404 with a specific detail so the FE can decide whether to
        # toast or no-op (the button is disabled when pages.length===0
        # already, so this is a "raced delete after the click" guard).
        raise NotFoundError("Challenge has no pages to bundle")

    # Single SELECT IN over the unique template_id set. Eager-load
    # ``items`` so the per-page render below doesn't hit the DB N more
    # times. ``user_scoped_select`` already pins the templates to the
    # current user — cross-user template_ids would have been rejected
    # at page-create time but the scoped select is the belt-and-braces
    # rule across this codebase.
    template_ids = {page.template_id for page in pages}
    templates_stmt = (
        user_scoped_select(Template, current_user)
        .where(Template.id.in_(template_ids))
        .options(selectinload(Template.items))
    )
    templates_result = await session.execute(templates_stmt)
    templates_by_id: dict[UUID, Template] = {
        tpl.id: tpl for tpl in templates_result.scalars().unique().all()
    }

    # Concatenation: pypdf's PdfWriter accepts BytesIO via .append() and
    # emits a single concatenated stream on .write(). We hold every
    # per-page bytestream alive for the duration of the writer because
    # PdfReader does NOT eagerly copy the underlying buffer — it reads
    # lazily on .write(). Closing or freeing the BytesIO before the
    # writer is .write()n would corrupt the bundle.
    writer = PdfWriter()
    leg_streams: list[io.BytesIO] = []  # keep-alive list

    # Cast for the renderer signature. ``pdf_variant`` already passed
    # the closed-set check above, so the cast is sound; the renderer
    # also runtime-validates against PDF_VARIANTS (defense in depth).
    chosen_variant = cast(PdfVariant, pdf_variant)

    # Defensive 404: every page must point at a template the user owns.
    # Validate up-front so a missing template does NOT cancel a bunch
    # of in-flight renders later.
    for page in pages:
        if templates_by_id.get(page.template_id) is None:
            logger.warning(
                "Bundle skipped: template %s missing for page %s in "
                "challenge %s",
                page.template_id,
                page.id,
                challenge_id,
            )
            raise NotFoundError("Template not found")

    # Render every page off the event loop, ONE AT A TIME.
    #
    # WeasyPrint is sync + CPU-bound. Calling it directly from an
    # ``async`` handler blocks the event loop for the WHOLE bundle
    # (~25s for 120 pages); uvicorn's keep-alive ping misses, the
    # Next.js rewrite in front of the api sees an ECONNRESET, and
    # the user gets a 500 toast. Wrapping each render in
    # ``asyncio.to_thread`` releases the loop in between pages so
    # the keep-alive pings keep flowing.
    #
    # Why serial and NOT ``asyncio.gather`` of multiple to_threads:
    # WeasyPrint + cairo + the Python GIL contend hard under
    # parallel renders — empirically a 4-way parallel bundle was
    # ~2x SLOWER than serial on the dev box (lock thrash > extra
    # cores). For a CPU-bound sync C-extension chain the
    # straightforward serial loop is the right answer.
    for page in pages:
        try:
            pdf_bytes = await asyncio.to_thread(
                _render_page_pdf_sync,
                page,
                templates_by_id[page.template_id],
                chosen_variant,
            )
        except Exception as exc:  # noqa: BLE001 — renderer has no typed base
            logger.exception(
                "PDF bundle render failed for challenge_id=%s page_id=%s",
                challenge_id,
                page.id,
            )
            for stream in leg_streams:
                stream.close()
            raise RenderError() from exc

        leg = io.BytesIO(pdf_bytes)
        leg_streams.append(leg)
        # ``append`` consumes the entire reader; pypdf is happy with
        # BytesIO as long as the underlying buffer outlives the writer
        # (we keep ``leg_streams`` alive until the writer finishes).
        writer.append(PdfReader(leg))

    # Serialize the concatenated bundle into a fresh BytesIO. After
    # this point the per-page legs can be discarded — but Python's GC
    # will sweep them on function exit anyway, so we don't bother
    # closing them explicitly here.
    bundle_buffer = io.BytesIO()
    writer.write(bundle_buffer)
    bundle_buffer.seek(0)

    filename = f"{_slugify_for_filename(challenge.name)}-bundle.pdf"
    return StreamingResponse(
        bundle_buffer,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@pages_router.put(
    "/{page_id}/items/{template_item_id}",
    response_model=ItemResultRead,
    summary="Upsert a checkbox item_result on a page",
)
async def upsert_item_result(
    page_id: UUID,
    template_item_id: UUID,
    payload: ItemResultUpsertRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ItemResultRead:
    """Insert or update the :class:`ItemResult` for a page and item.

    Upsert semantics: lookup by ``UNIQUE(page_instance_id,
    template_item_id)``; if a row exists it is UPDATED in place,
    otherwise INSERTED. Either way returns 200 with the current row
    shape (not 201 — the client cannot tell upsert vs update without
    round-tripping state, and the M3 frontend pattern assumes 200 for
    idempotent writes).

    Validation chain (spec R3 / R4 / R5 from
    ``spec/api-item-results``):

    1. **Page ownership** — :func:`_fetch_page_or_404` resolves the
       page through the ``challenges.user_id`` JOIN; cross-user / unknown
       ``page_id`` returns 404.
    2. **Template-item ownership** — the :class:`TemplateItem` is
       loaded via :func:`user_scoped_select` on its parent
       :class:`Template`. Cross-user / unknown ``template_item_id``
       returns 404. Additionally the item's parent template MUST match
       the page's ``template_id`` (otherwise the caller is mixing
       templates across a page boundary) — mismatch returns 404.

    The polymorphic value validation (zero-or-multiple value fields,
    type-vs-payload mismatch, empty-string normalization) is gone after
    the post-M7 polish — there is only one value column, ``value_bool``,
    and the schema mandates it as required, so a missing payload trips
    Pydantic's standard 422 validator.

    ``source`` is always ``'manual'`` on M4 writes (proposal NG3 — no
    CV/OCR path on this endpoint). ``scan_id`` stays NULL for the same
    reason. ``corrected_manually`` stays False on insert.

    Parameters:
        page_id: UUIDv7 of the target page (path param).
        template_item_id: UUIDv7 of the target item (path param).
        payload: Validated :class:`ItemResultUpsertRequest` body.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The inserted or updated :class:`ItemResultRead`.

    Raises:
        NotFoundError: When the page or template_item is not reachable
            by the current user, or when the template_item belongs to
            a template different from the page's ``template_id``.
    """

    page = await _fetch_page_or_404(session, current_user, page_id)
    item = await _fetch_template_item_or_404(
        session,
        current_user,
        template_item_id,
    )

    # Guardrail: the item must belong to the SAME template the page was
    # rendered from. A caller who mixes templates (e.g. item from
    # template A on a page rendered from template B) gets 404 — spec
    # R5 on cross-user-guardrails, which extends to "no template
    # crossing".
    if item.template_id != page.template_id:
        raise NotFoundError("Template item not found on this page's template")

    # Upsert: does a row already exist for (page, item)?
    existing_stmt = page_scoped_select(ItemResult, current_user).where(
        ItemResult.page_instance_id == page.id,
        ItemResult.template_item_id == item.id,
    )
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()

    if existing is None:
        result = ItemResult(
            page_instance_id=page.id,
            template_item_id=item.id,
            value_bool=payload.value_bool,
            source="manual",
            corrected_manually=False,
        )
        session.add(result)
    else:
        existing.value_bool = payload.value_bool
        existing.source = "manual"
        result = existing

    await session.commit()
    await session.refresh(result)
    return ItemResultRead.model_validate(result)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _fetch_challenge_or_404(
    session: AsyncSession,
    user: User,
    challenge_id: UUID,
) -> Challenge:
    """Return the user-scoped challenge with ``challenge_id`` or raise 404.

    Mirrors the private helper in :mod:`daymark_api.routers.challenges`
    so the two routers observe identical "fetch, scope, 404" behavior
    — a shared helper would couple the two routers for no benefit,
    so each keeps its own minimal copy.
    """

    stmt = user_scoped_select(Challenge, user).where(Challenge.id == challenge_id)
    result = await session.execute(stmt)
    challenge = result.scalar_one_or_none()
    if challenge is None:
        raise NotFoundError("Challenge not found")
    return challenge


async def _fetch_template_or_404(
    session: AsyncSession,
    user: User,
    template_id: UUID,
) -> Template:
    """Return the user-scoped template with ``template_id`` or raise 404.

    Used by :func:`create_challenge_page` to verify the client-supplied
    ``template_id`` belongs to the authenticated user before the page
    snapshots ``template_version``. Cross-user template_id → 404.

    We do NOT filter on ``is_active`` here: creating a page from a
    soft-deleted template is legitimate (the soft-delete keeps history
    accessible; a fresh page is effectively a resurrection of that
    template's layout). If product ever changes its mind on this, the
    additional ``.where(Template.is_active.is_(True))`` is a one-line
    change.
    """

    stmt = user_scoped_select(Template, user).where(Template.id == template_id)
    result = await session.execute(stmt)
    template = result.scalar_one_or_none()
    if template is None:
        raise NotFoundError("Template not found")
    return template


async def _fetch_page_or_404(
    session: AsyncSession,
    user: User,
    page_id: UUID,
) -> PageInstance:
    """Return the user-scoped page with ``page_id`` or raise 404.

    Uses :func:`page_scoped_select` (ADR-020) so ownership is enforced
    through the ``challenges.user_id`` JOIN — the page has no direct
    ``user_id`` column.

    Eager-loads :attr:`PageInstance.item_results` via
    ``selectinload`` so the returned instance can be serialized by
    :class:`PageInstanceRead` without triggering a lazy load after
    commit.
    """

    stmt = (
        page_scoped_select(PageInstance, user)
        .where(PageInstance.id == page_id)
        .options(selectinload(PageInstance.item_results))
    )
    result = await session.execute(stmt)
    page = result.scalars().unique().one_or_none()
    if page is None:
        raise NotFoundError("Page not found")
    return page


async def _resolve_bulk_template_id(
    session: AsyncSession,
    user: User,
    challenge_id: UUID,
) -> UUID | None:
    """Pick the template the bulk auto-generate endpoint should snapshot.

    Resolution order (post-M10 follow-up):

    1. Most recently created :class:`PageInstance` for the challenge
       (user-scoped through ``page_scoped_select``). The user has
       already pinned a template by creating that page manually, so
       reusing it keeps the bulk-generated pages consistent with
       what they were just looking at.
    2. If the challenge has no pages yet, fall back to the user's
       only :class:`Template`. A single-template account is the
       common case in v1 (single-user app), so this handles the
       "first time using the bulk button on a brand-new challenge"
       path.
    3. Otherwise return ``None`` — the caller surfaces 422 with a
       hint to create the first page through the single-create
       dialog (which carries an explicit template_id field).
    """

    # Step 1 — last page's template.
    last_page_stmt = (
        page_scoped_select(PageInstance, user)
        .where(PageInstance.challenge_id == challenge_id)
        .with_only_columns(PageInstance.template_id)
        .order_by(PageInstance.created_at.desc(), PageInstance.id.desc())
        .limit(1)
    )
    last_template_id = (
        await session.execute(last_page_stmt)
    ).scalar_one_or_none()
    if last_template_id is not None:
        return last_template_id

    # Step 2 — user has exactly one template?
    templates_stmt = (
        user_scoped_select(Template, user)
        .with_only_columns(Template.id)
        .limit(2)
    )
    rows = (await session.execute(templates_stmt)).all()
    if len(rows) == 1:
        return rows[0][0]

    return None


async def _fetch_template_for_render(
    session: AsyncSession,
    user: User,
    template_id: UUID,
) -> Template:
    """Load ``template_id`` (user-scoped) with its items eager-loaded.

    Used exclusively by :func:`render_page`. Differs from
    :func:`_fetch_template_or_404` in that this variant eager-loads
    :attr:`Template.items` via ``selectinload`` so the renderer can
    build :class:`RenderItem` instances without triggering a lazy
    load. Cross-user / missing template ID → 404.

    The items are filtered and sorted at the handler layer (not in
    SQL) because the sort + ``is_active`` filter is small and the
    readability of a Python comprehension wins over a second WHERE
    clause on the relationship ``primaryjoin``.
    """

    stmt = (
        user_scoped_select(Template, user)
        .where(Template.id == template_id)
        .options(selectinload(Template.items))
    )
    result = await session.execute(stmt)
    template = result.scalar_one_or_none()
    if template is None:
        raise NotFoundError("Template not found")
    return template


def _unlink_pdf_best_effort(page_id: UUID) -> None:
    """Best-effort delete of the PDF for ``page_id`` under :data:`PDF_ROOT`.

    Invoked from :func:`delete_page` after the DB row is committed-
    gone. Swallows every filesystem error — the row is already gone,
    so failing to clean up the file is an ops-visible inconsistency
    (there will be a log line) but never a user-facing 500. Missing
    files are treated as success (``missing_ok=True``) so a page that
    was manually cleaned up out-of-band deletes cleanly.

    Also enforces the path-traversal descendant check (ADR-026 /
    spec path-traversal-safety-a): a tampered ``page_id`` that
    somehow produces a path escaping :data:`PDF_ROOT` refuses the
    unlink without touching the filesystem.
    """

    path = PDF_ROOT / f"{page_id}.pdf"
    try:
        resolved = path.resolve()
        root_resolved = PDF_ROOT.resolve()
        if (
            root_resolved not in resolved.parents
            and resolved != root_resolved
        ):
            logger.warning(
                "Refused to unlink path outside PDF_ROOT for page_id=%s path=%s",
                page_id,
                path,
            )
            return
        path.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 — swallow every unlink failure
        logger.warning(
            "PDF unlink failed for page_id=%s", page_id, exc_info=True,
        )


async def _fetch_template_item_or_404(
    session: AsyncSession,
    user: User,
    template_item_id: UUID,
) -> TemplateItem:
    """Return the template_item owned (transitively) by ``user`` or raise 404.

    :class:`TemplateItem` has no direct ``user_id`` column; we JOIN
    through :class:`Template` and filter by ``Template.user_id``. A
    cross-user or unknown ``template_item_id`` returns 404 with the
    same existence-non-leak rule every other handler uses.
    """

    stmt = (
        select(TemplateItem)
        .join(Template, Template.id == TemplateItem.template_id)
        .where(TemplateItem.id == template_item_id, Template.user_id == user.id)
    )
    result = await session.execute(stmt)
    item = result.scalar_one_or_none()
    if item is None:
        raise NotFoundError("Template item not found")
    return item


__all__ = ["challenges_pages_router", "pages_router"]
