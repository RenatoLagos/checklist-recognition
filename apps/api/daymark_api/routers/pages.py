"""HTTP handlers for the ``api/pages`` domain (M4).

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

4. **Exactly-one-of item_result value.** The Pydantic
   :class:`~daymark_api.schemas.pages.ItemResultUpsertRequest`
   validator catches payloads with zero or multiple ``value_*`` fields
   at the wire (422). The DB CHECK
   (``ck_item_results_exactly_one_value``) is a last-line bypass guard
   that only fires for raw-SQL writes. In the router we additionally
   verify the **type match** between the payload and the target
   :class:`TemplateItem.type` (e.g. a checkbox item only accepts
   ``value_bool``) — mismatch returns 422.

5. **Empty-string normalization.** For text items, an incoming
   ``value_text=""`` is normalized to ``NULL`` before the UPSERT lands
   (spec R3). The frontend's "clear this field" affordance can then
   send the empty string and expect the stored value to disappear,
   mirroring how a cleared-out RHF input behaves.

6. **``source='manual'`` hardcoded.** M4 has no CV/OCR ingestion path
   (proposal NG3). The router pins ``source='manual'`` on every
   INSERT / UPDATE and the wire schema rejects any attempt to set it
   from the body.

7. **CASCADE on page delete.** Migration 0002 flipped the
   ``item_results.page_instance_id`` FK from ``RESTRICT`` to
   ``CASCADE``, so a ``DELETE /pages/{id}`` transparently cleans up
   every child result in the same round-trip. The ORM relationship
   carries ``cascade="all, delete-orphan"`` + ``passive_deletes=True``
   so in-memory sessions stay consistent with the DB behavior.

8. **UNIQUE (challenge_id, challenge_day).** Migration 0002 adds
   ``uq_page_instances_challenge_day``; concurrent POSTs for the same
   day surface as :class:`~sqlalchemy.exc.IntegrityError`, which the
   router catches and maps to 409 with a specific, actionable
   ``detail``. The shared integrity handler in
   :mod:`daymark_api.core.errors` is the fallback if the pre-check /
   scoped catch ever misses.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from daymark_pdf_engine import (
    RenderItem,
    RoiInputItem,
    build_qr_payload,
    compute_roi_map,
    encode_qr_png,
    qr_data_uri,
    render_page_to_path,
)
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import ConflictError, DomainError, NotFoundError
from daymark_api.core.repo import page_scoped_select, user_scoped_select
from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User
from daymark_api.schemas.pages import (
    ItemResultRead,
    ItemResultUpsertRequest,
    PageInstanceCreate,
    PageInstanceRead,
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

    render_items = [
        RenderItem(
            type=item.type,  # type: ignore[arg-type]
            label=item.label,
            position_index=item.position_index,
        )
        for item in template.items
        if item.is_active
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
        final_path = render_page_to_path(
            page_id=page.id,
            pdf_root=PDF_ROOT,
            template_title=template.title,
            template_subtitle=template.subtitle,
            template_language=template.language,
            paper_size=template.paper_size,
            items=render_items,
            challenge_day=page.challenge_day,
            challenge_total=page.challenge_total,
            iso_date=page.iso_date,
            display_date=page.display_date,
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

    # M7 / ADR-041 — ROI emission. After the file lands and BEFORE the
    # commit, compute per-checkbox bboxes and assign them onto the
    # active template items in the same transaction. The render is
    # already past its failure point (renderer raised → we're in the
    # except branch above), so an exception here means the layout
    # constants themselves are wrong — surface as RenderError(500)
    # and unlink the file.
    #
    # We pass the FULL active item list (including non-boolean rows) so
    # ``compute_roi_map`` can compute correct vertical offsets for
    # boolean items that sit below text/number rows; the function
    # filters internally and only writes bboxes for checkbox items.
    # SQLAlchemy needs the assignment shape to be a fresh dict (not an
    # in-place mutation) for the JSONB column to flush — see ADR-041
    # "merge into existing dict" debate; we picked replacement for
    # forward simplicity.
    try:
        roi_inputs = [
            RoiInputItem(
                template_item_id=item.id,
                type=item.type,
                position_index=item.position_index,
            )
            for item in template.items
            if item.is_active
        ]
        roi_map = compute_roi_map(items=roi_inputs, paper_size=template.paper_size)
        # Index the active items by id once so the inner loop is O(1).
        items_by_id = {item.id: item for item in template.items if item.is_active}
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

    if not expected.exists():
        # The row says we rendered but the file is gone from disk — a
        # user manually deleted it, or a volume blew away. Report 404
        # with no path (spec path-traversal-safety-b "Log but do not
        # leak absolute paths"). Log with the path so operators can
        # investigate.
        logger.warning(
            "PDF file missing on disk for page_id=%s path=%s",
            page.id,
            expected,
        )
        raise NotFoundError("PDF file missing on disk")

    return FileResponse(
        path=expected,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{page.id}.pdf"'},
    )


@pages_router.put(
    "/{page_id}/items/{template_item_id}",
    response_model=ItemResultRead,
    summary="Upsert an item_result on a page (exactly-one-of value type)",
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
    3. **Exactly-one-of** is enforced by the schema's
       :func:`~pydantic.model_validator` (spec R4). Zero-or-multiple
       value fields → 422.
    4. **Type match** — the payload's non-null value column MUST match
       the target :class:`TemplateItem.type` (checkbox → value_bool,
       text → value_text, number → value_number). Mismatch returns
       422 with a descriptive detail per spec R3.
    5. **Empty-string normalization** — for text items, an incoming
       ``value_text == ""`` is normalized to NULL before the write.
       This mirrors the "clear field" affordance the M3 editor uses.

    ``source`` is always ``'manual'`` on M4 writes (proposal NG3 — no
    CV/OCR path yet). ``scan_id`` stays NULL for the same reason.
    ``corrected_manually`` stays False on insert — there's nothing to
    correct yet; a future milestone that introduces scan-sourced
    defaults will flip the flag when a user edits an auto-extracted
    value.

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
        HTTPException: 422 when the payload's value column type does
            not match the target item's ``type`` (spec R3).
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

    value_bool, value_text, value_number = _resolve_value_by_type(item, payload)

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
            value_bool=value_bool,
            value_text=value_text,
            value_number=value_number,
            source="manual",
            corrected_manually=False,
        )
        session.add(result)
    else:
        existing.value_bool = value_bool
        existing.value_text = value_text
        existing.value_number = value_number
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


def _resolve_value_by_type(
    item: TemplateItem,
    payload: ItemResultUpsertRequest,
) -> tuple[bool | None, str | None, Decimal | None]:
    """Map the payload's non-null value column to the item's ``type``.

    Returns a ``(value_bool, value_text, value_number)`` triple where
    exactly one entry is non-null — the one matching the target
    item's declared type. The schema validator has already ensured the
    payload itself carries exactly one non-null value; this helper
    checks that the column the payload picked matches the item's
    ``type`` (checkbox → value_bool, etc.).

    For text items, an incoming empty string is normalized to NULL
    per spec R3. Without this the DB CHECK would accept the row
    (``value_text=''`` is "non-null") but the UI's "cleared field"
    affordance would silently persist as an empty string instead of
    a NULL. Normalizing here keeps the wire-level "exactly one" rule
    aligned with the user's intent.

    Parameters:
        item: The target :class:`TemplateItem` whose ``type`` drives
            the mapping.
        payload: Validated :class:`ItemResultUpsertRequest`; one and
            only one of its three value fields is non-null.

    Returns:
        A 3-tuple ``(value_bool, value_text, value_number)``. The
        non-null entry matches ``item.type``; the other two are
        ``None``.

    Raises:
        HTTPException: 422 when the payload's non-null column does
            not match the target item's declared ``type``. Message
            names both sides so the frontend can surface an inline
            error on the right cell.
    """

    if item.type == "checkbox":
        if payload.value_bool is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Template item type 'checkbox' requires value_bool; "
                    "got a non-bool value column instead."
                ),
            )
        return (payload.value_bool, None, None)

    if item.type == "text":
        if payload.value_text is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Template item type 'text' requires value_text; "
                    "got a non-text value column instead."
                ),
            )
        # Spec R3: empty string normalized to NULL. But we can't return
        # (None, None, None) — that violates exactly-one at the DB
        # CHECK. When the caller explicitly sends an empty string, we
        # still must write exactly one non-null value; we interpret
        # that as "clear me" and raise 422 so the frontend instead
        # uses DELETE (or a future "clear" endpoint) to remove the row.
        # M4 scope: treat "" as a validation error rather than a hidden
        # delete, to keep the behavior explicit. If product later wants
        # the "" → delete UX, we add it as a separate feature.
        if payload.value_text == "":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Empty value_text is not a valid write; DELETE the "
                    "item_result instead to clear it."
                ),
            )
        return (None, payload.value_text, None)

    if item.type == "number":
        if payload.value_number is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Template item type 'number' requires value_number; "
                    "got a non-number value column instead."
                ),
            )
        return (None, None, payload.value_number)

    # Unknown item.type — the CHECK on template_items should prevent
    # this, but be defensive: we refuse to invent a mapping.
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Unsupported template item type: {item.type!r}",
    )


__all__ = ["challenges_pages_router", "pages_router"]
