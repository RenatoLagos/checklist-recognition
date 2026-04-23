"""HTTP handlers for the ``api/templates`` domain.

Exposes the full CRUD surface for :class:`~daymark_api.models.template.Template`
AND its nested :class:`~daymark_api.models.template_item.TemplateItem` children
(ADR-013 — items are nested-only under ``/templates/{template_id}/items``,
there is no top-level ``/items`` route):

Template routes
---------------
* ``GET  /api/v1/templates``                             — list (filters inactive by default)
* ``GET  /api/v1/templates/{id}``                        — detail (ignores ``is_active``)
* ``POST /api/v1/templates``                             — create
* ``PATCH /api/v1/templates/{id}``                       — partial update (may bump ``version``)
* ``DELETE /api/v1/templates/{id}``                      — soft delete (``is_active=False``)

Item routes (nested, added in Phase 3)
--------------------------------------
* ``POST   /api/v1/templates/{template_id}/items``               — create item; always bumps parent version
* ``PATCH  /api/v1/templates/{template_id}/items/{item_id}``     — partial update; always bumps parent version
* ``DELETE /api/v1/templates/{template_id}/items/{item_id}``     — hard delete; always bumps parent version
* ``POST   /api/v1/templates/{template_id}/items/reorder``       — full reorder inside a SAVEPOINT

Two helper functions, easy to confuse — here's the split
-------------------------------------------------------
There are TWO version-bump helpers in this module and their names are
deliberately close, so read this carefully before editing either:

* :func:`_bump_version_if_needed(template, updates)` — **conditional**.
  Used by the template PATCH route only. Inspects ``updates`` for
  layout-affecting fields (``layout_config``, ``paper_size``,
  ``language``) and appends ``version = current.version + 1`` when any
  of them is present. The caller then applies the returned dict to the
  ORM instance.

* :func:`bump_template_version(template)` — **unconditional**. Used by
  every item-mutation route (create / patch / delete / reorder).
  Increments ``template.version`` in place with no branching — the rule
  is "any item mutation is a new layout version, no exceptions". There
  is no return value; the ORM instance is mutated directly so a caller
  that forgets to ``setattr`` cannot accidentally skip the bump.

The two-helper split mirrors ADR-010 + ADR-012 + ADR-013: the template
PATCH path gets to be selective (because typos on ``name`` don't change
the printed page), but item mutations are always considered layout
changes (add / remove / reorder / retype a cell all alter the rendered
output). Collapsing them into one function with a boolean flag would
obscure that distinction at the call site, so we keep them separate.

Invariants every handler enforces:

1. **User-scoping.** Every query routes through
   :func:`daymark_api.core.repo.user_scoped_select`, which pins
   ``WHERE user_id = :user_id`` on the SQL. Cross-user access always
   returns 404 — we never leak existence by responding 403.
2. **Auth-derived ownership.** ``user_id`` is taken from the
   :func:`daymark_api.core.auth.get_current_user` dependency and is
   **never** read from the request body. The request schemas
   (:class:`TemplateCreate`, :class:`TemplateUpdate`,
   :class:`TemplateItemCreate`, :class:`TemplateItemUpdate`) do not
   declare ``user_id`` and inherit ``extra="forbid"`` from
   :class:`~daymark_api.schemas.common.StrictModel`, so a client
   attempting to forge the field gets 422. Items similarly do not
   accept ``template_id`` from the body — it's resolved from the path
   parameter.
3. **Parent-scope on every item route.** Every item route calls
   :func:`_fetch_template_or_404` to resolve the parent template
   through the user-scoping guardrail BEFORE touching
   ``template_items``. A cross-user template_id returns 404; a request
   that passes the parent check but references an item belonging to a
   DIFFERENT template (a "foreign item") also returns 404 — the item
   query is filtered by ``template_id = parent.id``.
4. **Version-bump on layout changes only (templates).** Per ADR-010,
   PATCHes on the template that touch ``layout_config``, ``paper_size``,
   or ``language`` increment ``version`` by exactly 1; other fields
   leave it alone.
5. **Version-bump on every item mutation.** Any create / update /
   delete / reorder under ``/templates/{id}/items`` bumps the parent
   template's ``version``. This is unconditional — see
   :func:`bump_template_version` above.
6. **Soft-delete on templates, hard-delete on items.** Per ADR-011,
   templates are never hard-deleted (historical ``page_instances`` embed
   ``template_version``); items ARE hard-deleted because the FK CASCADE
   to historical ``item_results`` is already defined at the DB level
   and nothing else references them.
7. **Full reorder inside a SAVEPOINT.** Per ADR-012, reorder is NOT
   partial — the payload must cover every item of the template. The
   handler opens a nested transaction via ``session.begin_nested()`` so
   all ``UPDATE``s and the version bump either commit together or roll
   back together. No DB UNIQUE on ``(template_id, position_index)``; the
   duplicate-position guard is at the schema layer.
8. **Eager-load items on template reads.** Every path that returns a
   :class:`~daymark_api.schemas.templates.TemplateRead` uses
   :func:`selectinload` on ``Template.items`` so serialization does not
   trigger a lazy load after the session has committed (the app uses
   ``expire_on_commit=False``, but ORM relationships are still
   lazy-by-default).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import NotFoundError
from daymark_api.core.repo import user_scoped_select
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User
from daymark_api.schemas.templates import (
    TemplateCreate,
    TemplateItemCreate,
    TemplateItemRead,
    TemplateItemReorderRequest,
    TemplateItemUpdate,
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

Item mutations bypass this set entirely — adding, patching, deleting,
or reordering an item always bumps the parent template version. See
:func:`bump_template_version` (unconditional) vs
:func:`_bump_version_if_needed` (conditional, template-PATCH only).
"""


def _bump_version_if_needed(
    current: Template,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Return ``updates`` extended with ``version`` when layout changed.

    **Conditional** bump — used only by the template PATCH route. For
    the unconditional item-mutation path see :func:`bump_template_version`.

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
    """

    if _LAYOUT_AFFECTING_FIELDS.isdisjoint(updates.keys()):
        return updates
    return {**updates, "version": current.version + 1}


def bump_template_version(template: Template) -> None:
    """Unconditionally increment ``template.version`` by 1.

    **Unconditional** bump — used by every item-mutation route
    (create / patch / delete / reorder). For the conditional
    template-PATCH path see :func:`_bump_version_if_needed`.

    ADR-010 says any change to the rendered layout produces a new
    layout version, and ADR-013 says items are part of the rendered
    layout; therefore every item mutation is a new version with no
    further analysis. Collapsing this into the conditional helper
    (e.g. by threading a synthetic flag) would hide the "always" rule
    from the call site, so we keep it as a dedicated named helper.

    The bump is done in-place on the ORM instance — no return value —
    because that's how the item handlers already work: they fetch the
    parent, mutate the item, and commit the unit of work. The parent
    ``UPDATE`` rides along on the same flush. A caller that forgot to
    invoke this helper would leave the parent's ``version`` stale;
    tests in ``test_template_items_crud.py`` and
    ``test_template_items_reorder.py`` pin the increment on every
    mutation path, so a regression fails fast.

    Parameters:
        template: The :class:`Template` ORM instance whose children
            just changed. Must be attached to the current session.

    Returns:
        None. The instance is mutated in place.
    """

    template.version += 1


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
        # Tiebreak by id.desc() — rows created within the same microsecond
        # would otherwise have ambiguous order. UUIDv7 ids are time-ordered,
        # so id.desc() is a stable proxy for "newest first" that matches
        # created_at.desc() intent.
        .order_by(Template.created_at.desc(), Template.id.desc())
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


# ---------------------------------------------------------------------------
# Nested item routes (ADR-013 — nested-only, no top-level /items)
# ---------------------------------------------------------------------------


@router.post(
    "/{template_id}/items",
    response_model=TemplateItemRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a template item (always bumps parent version)",
)
async def create_template_item(
    template_id: UUID,
    payload: TemplateItemCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TemplateItemRead:
    """Create a new item under ``template_id`` owned by the current user.

    Behavior:

    * Resolves the parent via :func:`_fetch_template_or_404`, so a
      cross-user or missing ``template_id`` returns 404 before any
      item-level work happens.
    * When ``payload.position_index`` is ``None``, computes the next
      position as ``max(existing.position_index) + 1`` (or ``0`` when
      the template has no items yet). Explicit values from the payload
      are honored as-is — ADR-012 does not enforce position uniqueness
      at the DB layer, so a caller who picks a colliding value gets
      whatever ordering Postgres happens to return.
    * Calls :func:`bump_template_version` unconditionally — any item
      mutation is a new layout version (ADR-010 / ADR-013).
    * Commits the unit of work, refreshes the item so server-assigned
      columns (``id``, ``created_at``, ``is_active``) are populated,
      and returns ``TemplateItemRead``.

    Parameters:
        template_id: UUIDv7 of the parent template (path param).
        payload: Validated :class:`TemplateItemCreate` body.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The newly-inserted item serialized as :class:`TemplateItemRead`.
    """

    template = await _fetch_template_or_404(session, current_user, template_id)

    if payload.position_index is None:
        position_index = await _next_position_index(session, template.id)
    else:
        position_index = payload.position_index

    item = TemplateItem(
        template_id=template.id,
        label=payload.label,
        description=payload.description,
        type=payload.type,
        position_index=position_index,
        roi_config=payload.roi_config,
        is_required=payload.is_required,
    )
    session.add(item)
    bump_template_version(template)

    await session.commit()
    await session.refresh(item)
    return TemplateItemRead.model_validate(item)


@router.patch(
    "/{template_id}/items/{item_id}",
    response_model=TemplateItemRead,
    summary="Partially update a template item (always bumps parent version)",
)
async def update_template_item(
    template_id: UUID,
    item_id: UUID,
    payload: TemplateItemUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TemplateItemRead:
    """Apply a partial update to an item and bump the parent version.

    Resolves parent first (user-scope guard), then loads the item
    filtered by ``template_id = parent.id AND id = item_id``. That
    second filter is the "foreign item" guard: a request to
    ``PATCH /templates/A/items/{id-of-item-owned-by-B}`` returns 404,
    not 200, because the item query scopes by the authenticated
    template.

    Applies ``model_dump(exclude_unset=True)`` so the contract mirrors
    the template PATCH route — omitted keys leave the existing column
    values untouched. The parent version is bumped unconditionally
    (ADR-010 / ADR-013) even when the caller's update dict is empty;
    an empty PATCH is still an "HTTP mutation attempt" and returning
    the item unchanged would silently swallow it, so we keep the
    behavior simple: non-empty payload → apply + bump; empty payload
    → bump only (which matches "a PATCH that touched the items
    collection, however trivially, produced a new layout version").

    Parameters:
        template_id: UUIDv7 of the parent template (path param).
        item_id: UUIDv7 of the target item (path param).
        payload: Validated :class:`TemplateItemUpdate` body.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The updated item as :class:`TemplateItemRead`.

    Raises:
        NotFoundError: When the parent is not owned by the current
            user, or when no item with ``item_id`` exists **under that
            parent** (foreign items are a 404).
    """

    template = await _fetch_template_or_404(session, current_user, template_id)
    item = await _fetch_item_or_404(session, template.id, item_id)

    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(item, key, value)

    bump_template_version(template)

    await session.commit()
    await session.refresh(item)
    return TemplateItemRead.model_validate(item)


@router.delete(
    "/{template_id}/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hard-delete a template item (always bumps parent version)",
)
async def delete_template_item(
    template_id: UUID,
    item_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Hard-delete the item and bump the parent template's version.

    Per ADR-011, items are hard-deleted (not soft-deleted like
    templates): historical ``item_results`` rows that referenced the
    item are handled by the DB-level FK CASCADE, so the row can
    disappear without leaving orphans. ORM-level
    ``session.delete(item)`` triggers the UNITOFWORK DELETE; the
    CASCADE at the FK handles dependents.

    Cross-user and foreign-item requests both return 404 (same rule
    as PATCH).

    Parameters:
        template_id: UUIDv7 of the parent template.
        item_id: UUIDv7 of the item to delete.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        An empty :class:`~fastapi.Response` with status 204.

    Raises:
        NotFoundError: When the parent is not owned by the user or the
            item does not belong to that parent.
    """

    template = await _fetch_template_or_404(session, current_user, template_id)
    item = await _fetch_item_or_404(session, template.id, item_id)

    await session.delete(item)
    bump_template_version(template)

    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{template_id}/items/reorder",
    response_model=list[TemplateItemRead],
    summary="Full reorder of a template's items inside a SAVEPOINT (ADR-012)",
)
async def reorder_template_items(
    template_id: UUID,
    payload: TemplateItemReorderRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[TemplateItemRead]:
    """Rewrite every item's ``position_index`` in one atomic operation.

    Per ADR-012 this is a **full** reorder: the payload MUST cover
    exactly the set of item IDs belonging to ``template_id`` — no
    missing rows, no foreign rows (rows from another template), no
    rows from a different user. Mismatch on the set returns 422 with
    a descriptive ``detail`` explaining whether the payload was short
    (missing items) or contained unknown ids (foreign / deleted).

    Schema-layer guards already enforce "no duplicate ids in the
    payload" and "no duplicate position_index values in the payload"
    (see :class:`TemplateItemReorderRequest._reject_duplicates`), so
    the handler only needs to validate "set equality with the DB".

    Atomicity is critical because ADR-012 deliberately removed the DB
    UNIQUE on ``(template_id, position_index)``: mid-transaction two
    rows MAY briefly share a position_index, and without a SAVEPOINT
    a failure at that moment would commit a corrupt partial reorder.
    The handler opens ``session.begin_nested()`` so all per-row
    UPDATEs + the parent version bump either land together or roll
    back together. The outer ``session.commit()`` releases the
    SAVEPOINT once the inner block exits cleanly; any exception
    raised inside the ``async with`` triggers a SAVEPOINT rollback
    before re-raising.

    Parameters:
        template_id: UUIDv7 of the parent template (path param).
        payload: Validated :class:`TemplateItemReorderRequest` body.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; the nested savepoint lives
            inside the request's top-level transaction.

    Returns:
        The updated items serialized as ``list[TemplateItemRead]``,
        sorted by the new ``position_index`` so the caller gets the
        post-reorder rendering order back directly.

    Raises:
        HTTPException: 422 when the payload's ID set does not exactly
            match the DB's ID set for the template.
        NotFoundError: 404 when the parent template is not owned by
            the current user.
    """

    template = await _fetch_template_or_404(session, current_user, template_id)

    items = await _fetch_all_items_for_template(session, template.id)
    db_ids = {item.id for item in items}
    payload_ids = {entry.id for entry in payload.items}

    missing = db_ids - payload_ids
    unknown = payload_ids - db_ids
    if missing or unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Reorder payload does not cover all items for this template "
                f"(missing={sorted(str(i) for i in missing)}, "
                f"unknown={sorted(str(i) for i in unknown)})."
            ),
        )

    index_by_id = {item.id: item for item in items}

    async with session.begin_nested():
        for entry in payload.items:
            item = index_by_id[entry.id]
            item.position_index = entry.position_index
            # Explicit flush per mutation so monkeypatched ``flush``
            # tests can force an exception mid-loop (see
            # ``test_reorder_atomicity_on_failure``). Without this
            # flush the updates would batch on the final commit and
            # a mid-loop failure would be unreachable.
            await session.flush()
        bump_template_version(template)
        await session.flush()

    await session.commit()

    # Re-read in canonical order so the response reflects the new layout.
    refreshed = sorted(
        index_by_id.values(),
        key=lambda item: item.position_index,
    )
    return [TemplateItemRead.model_validate(item) for item in refreshed]


async def _next_position_index(session: AsyncSession, template_id: UUID) -> int:
    """Return the next ``position_index`` for a new item on ``template_id``.

    Reads ``MAX(position_index) + 1`` from the DB. Returns ``0`` when
    the template has no items yet — the "append to empty" case. This
    is a best-effort helper: two concurrent inserts can pick the same
    index (ADR-012 deliberately removed the DB UNIQUE on
    ``(template_id, position_index)``), but v1 is single-user and a
    race at this layer is not a concern. Multi-user hardening is a
    future problem.

    Parameters:
        session: Active :class:`AsyncSession`.
        template_id: UUIDv7 of the parent template.

    Returns:
        An integer ``>= 0`` suitable for an item insert.
    """

    stmt = select(TemplateItem.position_index).where(
        TemplateItem.template_id == template_id,
    )
    result = await session.execute(stmt)
    positions = result.scalars().all()
    if not positions:
        return 0
    return max(positions) + 1


async def _fetch_item_or_404(
    session: AsyncSession,
    template_id: UUID,
    item_id: UUID,
) -> TemplateItem:
    """Return the item ``(template_id, item_id)`` or raise 404.

    Scoped to a specific parent ``template_id`` so a foreign-item
    request (item belongs to a DIFFERENT template but the caller
    passed THIS template in the path) returns 404, not 200. The
    caller is responsible for having already verified the parent's
    user-scope via :func:`_fetch_template_or_404` — this helper does
    NOT re-check user ownership because the parent resolution already
    did.

    Parameters:
        session: Active :class:`AsyncSession`.
        template_id: UUIDv7 of the parent template (already
            user-scoped by the caller).
        item_id: UUIDv7 of the target item.

    Returns:
        The matched :class:`TemplateItem`.

    Raises:
        NotFoundError: When no item with ``item_id`` belongs to
            ``template_id``.
    """

    stmt = (
        select(TemplateItem)
        .where(TemplateItem.template_id == template_id)
        .where(TemplateItem.id == item_id)
    )
    result = await session.execute(stmt)
    item = result.scalar_one_or_none()
    if item is None:
        raise NotFoundError("Template item not found")
    return item


async def _fetch_all_items_for_template(
    session: AsyncSession,
    template_id: UUID,
) -> list[TemplateItem]:
    """Return every item of ``template_id`` ordered by current position.

    Used by the reorder handler to (a) compute the set of DB IDs and
    (b) obtain ORM instances to mutate inside the SAVEPOINT. Ordering
    by ``position_index`` is not required for correctness — the set
    check does not care about order — but it stabilizes the output
    when debugging failed payloads.

    Parameters:
        session: Active :class:`AsyncSession`.
        template_id: UUIDv7 of the parent template (already user-scoped).

    Returns:
        A list of :class:`TemplateItem` rows; may be empty.
    """

    stmt = (
        select(TemplateItem)
        .where(TemplateItem.template_id == template_id)
        .order_by(TemplateItem.position_index)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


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
