"""HTTP handlers for the ``api/templates`` domain.

Exposes the full CRUD surface for :class:`~daymark_api.models.template.Template`:

* ``GET  /api/v1/templates``             — list (filters inactive by default)
* ``GET  /api/v1/templates/{id}``        — detail (ignores ``is_active``)
* ``POST /api/v1/templates``             — create
* ``PATCH /api/v1/templates/{id}``       — partial update (may bump ``version``)
* ``DELETE /api/v1/templates/{id}``      — soft delete (``is_active=False``)

Invariants every handler enforces:

1. **User-scoping.** Every query routes through
   :func:`daymark_api.core.repo.user_scoped_select`, which pins
   ``WHERE user_id = :user_id`` on the SQL. Cross-user access always
   returns 404 — we never leak existence by responding 403.
2. **Auth-derived ownership.** ``user_id`` is taken from the
   :func:`daymark_api.core.auth.get_current_user` dependency and is
   **never** read from the request body. The request schemas
   (:class:`TemplateCreate`, :class:`TemplateUpdate`) do not declare
   ``user_id`` and inherit ``extra="forbid"`` from
   :class:`~daymark_api.schemas.common.StrictModel`, so a client
   attempting to forge the field gets 422.
3. **Version-bump on layout changes only.** Per ADR-010, PATCHes that
   touch ``layout_config``, ``paper_size``, or ``language`` increment
   ``version`` by exactly 1; other fields (``name``, ``title``,
   ``subtitle``, ``is_active``) leave it alone. The helper
   :func:`_bump_version_if_needed` encodes the rule so Phase 3's items
   routes can reuse it when item mutations also need to bump the
   parent's version.
4. **Soft-delete on templates.** DELETE flips ``is_active`` to False
   and returns 204; the row stays in the DB so historical
   ``page_instances`` rows (which embed ``template_version``) remain
   reproducible. Calling DELETE on an already-inactive row is
   idempotent — also returns 204 — so retrying a DELETE that won the
   race does not surface as a 404.
5. **Eager-load items.** Every path that returns a
   :class:`~daymark_api.schemas.templates.TemplateRead` uses
   :func:`selectinload` on ``Template.items`` so serialization does not
   trigger a lazy load after the session has committed (the app uses
   ``expire_on_commit=False``, but ORM relationships are still
   lazy-by-default).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import NotFoundError
from daymark_api.core.repo import user_scoped_select
from daymark_api.models.template import Template
from daymark_api.models.user import User
from daymark_api.schemas.templates import (
    TemplateCreate,
    TemplateRead,
    TemplateUpdate,
)

router = APIRouter(prefix="/templates", tags=["templates"])

_LAYOUT_AFFECTING_FIELDS: frozenset[str] = frozenset(
    {"layout_config", "paper_size", "language"},
)
"""Set of template columns whose mutation triggers a ``version`` bump.

Defined per ADR-010: any change to the printed layout is observable to
downstream ``page_instances`` (which snapshot ``template_version``), so
those rows must be able to say "I was printed from version N" and have
that be a stable identifier. Non-layout fields (display name, title,
subtitle, soft-delete flag) do not affect the rendered output and thus
do not bump the counter.

Phase 3 will wrap this helper for item mutations — any CRUD on
``template_items`` must bump the parent template's version too, since
items are part of the rendered layout.
"""


def _bump_version_if_needed(
    current: Template,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Return ``updates`` extended with ``version`` when layout changed.

    Implements ADR-010. The caller passes the current ORM instance
    (read from the DB inside the same request) plus the post-
    ``exclude_unset`` update dict; if any key in ``updates`` falls in
    :data:`_LAYOUT_AFFECTING_FIELDS`, we append ``version = current.version + 1``
    so the ORM applies both changes atomically on the same INSERT /
    UPDATE the handler is about to emit.

    The rule is "bump once per request, not once per field": editing
    ``layout_config`` AND ``paper_size`` in one PATCH call adds 1 to
    ``version`` — not 2. This matches the semantic "this HTTP request
    produced one new printable layout" regardless of how many columns
    the caller changed.

    Parameters:
        current: The :class:`Template` instance fetched inside the
            current request. Must have its ``version`` attribute loaded.
        updates: The caller's update dict, typically produced by
            :meth:`pydantic.BaseModel.model_dump` with
            ``exclude_unset=True``.

    Returns:
        A new dict: same keys as ``updates`` plus a ``version`` entry
        when the intersection is non-empty; unchanged (same object) when
        no layout-affecting field is present.

    Notes:
        Phase 3 introduces a thin wrapper so items routes can bump the
        parent template's version on any items mutation (create /
        update / delete / reorder) — the wrapper will reuse this helper
        by calling it with ``{"__items_changed__": True}`` or similar
        and treating the synthetic key as a layout-affecting signal.
        That indirection is NOT shipped in Phase 2.
    """

    if _LAYOUT_AFFECTING_FIELDS.isdisjoint(updates.keys()):
        return updates
    return {**updates, "version": current.version + 1}


@router.get(
    "",
    response_model=list[TemplateRead],
    summary="List templates owned by the current user",
)
async def list_templates(
    include_inactive: bool = Query(
        default=False,
        description=(
            "When true, include soft-deleted (is_active=False) templates "
            "in the response. Default false matches the editor UI's "
            "'show only active' default."
        ),
    ),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[TemplateRead]:
    """Return every template owned by the authenticated user.

    ``is_active=True`` is enforced at the query layer unless the caller
    opts in via ``?include_inactive=true`` — matching the editor UI's
    default behavior. Results are ordered by ``created_at DESC`` so the
    most recently created template is first (the usual UX expectation
    for "templates you're currently working on").

    Items are eager-loaded via
    :func:`sqlalchemy.orm.selectinload` so the returned
    :class:`TemplateRead` instances carry their nested ``items`` array
    without triggering a lazy load per row.

    Parameters:
        include_inactive: If true, do not filter on ``is_active``.
            Default false.
        current_user: Auth-resolved :class:`User` (FastAPI dep).
        session: Request-scoped :class:`AsyncSession` (FastAPI dep).

    Returns:
        A list of :class:`TemplateRead` models — possibly empty.
    """

    stmt = (
        user_scoped_select(Template, current_user)
        .options(selectinload(Template.items))
        .order_by(Template.created_at.desc())
    )
    if not include_inactive:
        stmt = stmt.where(Template.is_active.is_(True))

    result = await session.execute(stmt)
    templates = result.scalars().unique().all()
    return [TemplateRead.model_validate(tpl) for tpl in templates]


@router.get(
    "/{template_id}",
    response_model=TemplateRead,
    summary="Get a single template (including soft-deleted)",
)
async def get_template(
    template_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TemplateRead:
    """Return the template identified by ``template_id``.

    Per ADR-011, detail reads **ignore** ``is_active`` — a soft-deleted
    template is still fetchable by ID so page-history views rendered
    from stored ``page_instances`` can resolve the template snapshot
    even after the user hid it from their main list.

    Cross-user access returns 404, never 403: we do not reveal that a
    template belonging to another user exists. This matches the spec's
    existence-non-leak rule.

    Parameters:
        template_id: UUIDv7 of the template to fetch.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session.

    Returns:
        The matching :class:`TemplateRead`.

    Raises:
        NotFoundError: When no template with that ID is owned by the
            current user (regardless of ``is_active``).
    """

    template = await _fetch_template_or_404(session, current_user, template_id)
    return TemplateRead.model_validate(template)


@router.post(
    "",
    response_model=TemplateRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new template owned by the current user",
)
async def create_template(
    payload: TemplateCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TemplateRead:
    """Create a template owned by the authenticated user.

    ``user_id`` is taken from :func:`get_current_user` and is not
    readable from the request body (the schema rejects it via
    ``extra="forbid"``). ``version`` is initialized by the DB default
    to ``1`` and is never accepted from the wire.

    Parameters:
        payload: Validated :class:`TemplateCreate` body.
        current_user: Auth-resolved :class:`User` (supplies ``user_id``).
        session: Request-scoped session; committed on success.

    Returns:
        The newly-inserted template serialized as :class:`TemplateRead`.
        The ``items`` list is empty for a freshly-created row.
    """

    template = Template(
        user_id=current_user.id,
        name=payload.name,
        title=payload.title,
        subtitle=payload.subtitle,
        paper_size=payload.paper_size,
        language=payload.language,
        layout_config=payload.layout_config,
    )
    session.add(template)
    await session.commit()
    await session.refresh(template, attribute_names=["items"])
    return TemplateRead.model_validate(template)


@router.patch(
    "/{template_id}",
    response_model=TemplateRead,
    summary="Partially update a template (layout changes bump version)",
)
async def update_template(
    template_id: UUID,
    payload: TemplateUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TemplateRead:
    """Apply the caller's partial update to the template.

    Uses ``model_dump(exclude_unset=True)`` so only the keys the client
    actually sent are applied — omitted keys leave the existing column
    values untouched. Before the ORM mutation, we route through
    :func:`_bump_version_if_needed` to enforce ADR-010: layout-affecting
    fields (``layout_config``, ``paper_size``, ``language``) trigger a
    single ``version`` increment on the same request.

    Cross-user access returns 404 (same rule as GET detail).

    Parameters:
        template_id: UUIDv7 of the template to mutate.
        payload: Validated :class:`TemplateUpdate` body. Every field is
            optional; only the ones explicitly sent are applied.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The updated template as :class:`TemplateRead`.

    Raises:
        NotFoundError: When the target is not owned by the current
            user.
    """

    template = await _fetch_template_or_404(session, current_user, template_id)

    updates = payload.model_dump(exclude_unset=True)
    if updates:
        updates = _bump_version_if_needed(template, updates)
        for key, value in updates.items():
            setattr(template, key, value)
        await session.commit()
        await session.refresh(template, attribute_names=["items"])

    return TemplateRead.model_validate(template)


@router.delete(
    "/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft-delete a template (sets is_active=False)",
)
async def delete_template(
    template_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Soft-delete the template by flipping ``is_active`` to False.

    Per ADR-011, templates are never hard-deleted — historical
    ``page_instances`` rows embed ``template_version`` and must be able
    to resolve back to their source template for reprints. Flipping
    ``is_active`` hides the row from the default list query without
    losing data.

    The operation is **idempotent**: a second DELETE on an already-
    inactive template still returns 204. This matches the spec's
    "deleting twice must not surface an error" rule and is the
    HTTP-idiomatic behavior for idempotent resources (a 404 on the
    second call would imply the row vanished, which is misleading for a
    soft-delete).

    Parameters:
        template_id: UUIDv7 of the template to soft-delete.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        An empty :class:`~fastapi.Response` with status 204.

    Raises:
        NotFoundError: Only when the row genuinely does not exist for
            the current user — an already-inactive row is **not** a
            404 (see the idempotency note above).
    """

    template = await _fetch_template_or_404(session, current_user, template_id)

    if template.is_active:
        template.is_active = False
        await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _fetch_template_or_404(
    session: AsyncSession,
    user: User,
    template_id: UUID,
) -> Template:
    """Return the user-scoped template with ``template_id`` or raise 404.

    Private helper shared by every handler that operates on a single
    template. Centralizing the "select, eager-load items, scope to
    user, raise NotFound if missing" pattern means every route observes
    the same behavior — a cross-user request cannot accidentally
    succeed in one handler because someone forgot the user-scoping
    filter.

    Parameters:
        session: Active :class:`AsyncSession`.
        user: Auth-resolved :class:`User`.
        template_id: UUIDv7 to look up.

    Returns:
        The matched :class:`Template` with ``items`` eager-loaded.

    Raises:
        NotFoundError: When no row with that ID belongs to ``user``.
    """

    stmt = (
        user_scoped_select(Template, user)
        .options(selectinload(Template.items))
        .where(Template.id == template_id)
    )
    result = await session.execute(stmt)
    template = result.scalar_one_or_none()
    if template is None:
        raise NotFoundError("Template not found")
    return template


__all__ = ["router"]
