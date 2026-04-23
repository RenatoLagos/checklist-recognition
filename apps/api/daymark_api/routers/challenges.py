"""HTTP handlers for the ``api/challenges`` domain.

Exposes the full CRUD surface for :class:`~daymark_api.models.challenge.Challenge`:

* ``GET    /api/v1/challenges``           — list (user-scoped, newest first)
* ``GET    /api/v1/challenges/{id}``      — detail (user-scoped → 404 cross-user)
* ``POST   /api/v1/challenges``           — create; owner is the authed user
* ``PATCH  /api/v1/challenges/{id}``      — partial update + FSM-guarded status
* ``DELETE /api/v1/challenges/{id}``      — **hard** delete; 409 when any
  ``page_instances.challenge_id`` references the row (ADR-014)

Invariants every handler enforces:

1. **User-scoping.** Every query routes through
   :func:`daymark_api.core.repo.user_scoped_select`, which pins
   ``WHERE user_id = :user_id`` on the SQL. Cross-user access always
   returns 404 — we never leak existence by responding 403.
2. **Auth-derived ownership.** ``user_id`` is taken from the
   :func:`daymark_api.core.auth.get_current_user` dependency and is
   **never** read from the request body. The request schemas
   (:class:`ChallengeCreate`, :class:`ChallengeUpdate`) do not declare
   ``user_id`` and inherit ``extra="forbid"`` from
   :class:`~daymark_api.schemas.common.StrictModel`, so a client
   attempting to forge the field gets 422.
3. **Status FSM.** The terminal states (``completed`` / ``abandoned``)
   are absorbing — once there, the challenge cannot return to
   ``active`` and cannot switch across terminals. The router enforces
   this on ``PATCH`` by comparing the post-load current status against
   the payload target; a forbidden transition produces a 422 with a
   descriptive ``detail``. The schema layer cannot do this check
   because it has no access to the row's current status (that lives in
   the DB).
4. **Hard delete with referential conflict guard.** Per ADR-014,
   challenges are hard-deleted. The DB-level FK on
   ``page_instances.challenge_id`` is ``ON DELETE RESTRICT``, so
   Postgres would raise :class:`~sqlalchemy.exc.IntegrityError` if we
   issued a naive ``DELETE`` against a referenced row; the shared
   handler in :mod:`daymark_api.core.errors` would then collapse that
   to a generic 409. We **pre-check** (``COUNT(*)`` on
   ``page_instances``) so the 409 response carries a specific,
   actionable ``detail`` (e.g. "Cannot delete challenge with existing
   pages (referenced by 3 page_instance row(s))") — much easier for
   the frontend to surface than a generic "Database constraint
   violated".
5. **Cross-field date validation.** ``start_date <= end_date`` when
   both are set, enforced at the schema layer on create and update.
   A PATCH that only sets ``end_date`` — leaving ``start_date``
   unchanged — is also checked post-merge: the router re-validates the
   pair after applying the update dict so a callers can't slip an
   inconsistent end date past the create-only check.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import ConflictError, NotFoundError
from daymark_api.core.repo import user_scoped_select
from daymark_api.models.challenge import Challenge
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.user import User
from daymark_api.schemas.challenges import (
    ChallengeCreate,
    ChallengeRead,
    ChallengeUpdate,
)

router = APIRouter(prefix="/challenges", tags=["challenges"])


_VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"completed", "abandoned"}),
    "completed": frozenset(),
    "abandoned": frozenset(),
}
"""Adjacency list for the challenge status FSM.

``active`` is the only non-terminal state; both ``completed`` and
``abandoned`` are absorbing (their adjacency sets are empty). Mirrors
the rules in the proposal and design: once a challenge has ended —
either successfully or not — it cannot be reopened or moved to the
other terminal. The dict keys must match every value of
:data:`~daymark_api.schemas.common.ChallengeStatus`; a missing key
would silently allow any transition out of that status, so if the
literal ever grows a new state, this table MUST grow with it.
"""


def _validate_status_transition(current: str, new: str) -> None:
    """Raise 422 when ``current → new`` is not an allowed status move.

    No-op when ``current == new`` so a PATCH that happens to include
    the existing status (e.g. a client that sends the whole record
    back) is not spuriously rejected. A truly forbidden transition
    raises :class:`fastapi.HTTPException` with status 422 and a
    descriptive ``detail`` that names both the source and the target —
    the frontend surfaces that directly.

    The check is done at the router layer, not the schema layer,
    because the allowed set depends on the row's *current* status —
    which only the DB knows.

    Parameters:
        current: The status the row currently holds (just read from
            the DB).
        new: The status the PATCH payload wants to move to.

    Raises:
        HTTPException: 422 when ``new`` is not in
            :data:`_VALID_TRANSITIONS[current]` and ``new != current``.
    """

    if current == new:
        return
    allowed = _VALID_TRANSITIONS.get(current, frozenset())
    if new not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot transition challenge from {current!r} to {new!r}",
        )


@router.get(
    "",
    response_model=list[ChallengeRead],
    summary="List challenges owned by the current user",
)
async def list_challenges(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[ChallengeRead]:
    """Return every challenge owned by the authenticated user.

    Results are ordered by ``created_at DESC`` so the most recently
    created challenge is first (matches the usual "challenges you're
    working on" UX). No soft-delete filter — challenges are
    hard-deleted per ADR-014, so every row in the table is by
    definition visible.

    Parameters:
        current_user: Auth-resolved :class:`User` (FastAPI dep).
        session: Request-scoped :class:`AsyncSession` (FastAPI dep).

    Returns:
        A list of :class:`ChallengeRead` models — possibly empty.
    """

    # Tiebreak by id.desc() — rows created within the same microsecond
    # would otherwise have ambiguous order. UUIDv7 ids are time-ordered,
    # so id.desc() is a stable proxy for "newest first" that matches
    # created_at.desc() intent.
    stmt = user_scoped_select(Challenge, current_user).order_by(
        Challenge.created_at.desc(),
        Challenge.id.desc(),
    )
    result = await session.execute(stmt)
    challenges = result.scalars().all()
    return [ChallengeRead.model_validate(ch) for ch in challenges]


@router.get(
    "/{challenge_id}",
    response_model=ChallengeRead,
    summary="Get a single challenge",
)
async def get_challenge(
    challenge_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ChallengeRead:
    """Return the challenge identified by ``challenge_id``.

    Cross-user access returns 404, never 403: we do not reveal that a
    challenge belonging to another user exists. This matches the
    existence-non-leak rule from the spec and is consistent with the
    templates router's behavior.

    Parameters:
        challenge_id: UUIDv7 of the challenge to fetch.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session.

    Returns:
        The matching :class:`ChallengeRead`.

    Raises:
        NotFoundError: When no challenge with that ID is owned by the
            current user.
    """

    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)
    return ChallengeRead.model_validate(challenge)


@router.post(
    "",
    response_model=ChallengeRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new challenge owned by the current user",
)
async def create_challenge(
    payload: ChallengeCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ChallengeRead:
    """Create a challenge owned by the authenticated user.

    ``user_id`` is taken from :func:`get_current_user` and is not
    readable from the request body (the schema rejects it via
    ``extra="forbid"``). The schema's ``model_validator`` has already
    enforced ``start_date <= end_date`` and ``total_days > 0`` at the
    wire boundary, so the handler can assume those invariants hold.

    Parameters:
        payload: Validated :class:`ChallengeCreate` body.
        current_user: Auth-resolved :class:`User` (supplies ``user_id``).
        session: Request-scoped session; committed on success.

    Returns:
        The newly-inserted challenge serialized as :class:`ChallengeRead`.
    """

    challenge = Challenge(
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        total_days=payload.total_days,
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=payload.status,
    )
    session.add(challenge)
    await session.commit()
    await session.refresh(challenge)
    return ChallengeRead.model_validate(challenge)


@router.patch(
    "/{challenge_id}",
    response_model=ChallengeRead,
    summary="Partially update a challenge (status FSM enforced)",
)
async def update_challenge(
    challenge_id: UUID,
    payload: ChallengeUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ChallengeRead:
    """Apply the caller's partial update to the challenge.

    Uses ``model_dump(exclude_unset=True)`` so only the keys the client
    actually sent are applied — omitted keys leave the existing column
    values untouched. Two extra invariants are enforced before the
    mutation lands:

    * **FSM.** If ``status`` is present in the payload, the router
      reads the row's current status and calls
      :func:`_validate_status_transition`. Forbidden moves
      (``completed → active``, ``completed → abandoned``,
      ``abandoned → completed``, ``abandoned → active``) raise 422.
    * **Cross-field date check.** When the payload sets only one of
      ``start_date`` / ``end_date``, the schema-level pair check cannot
      fire (only one half is in the payload). We re-check after the
      merge: if the post-update pair would violate
      ``start_date <= end_date``, we raise 422 with the same detail as
      the schema-level check.

    Cross-user access returns 404 (same rule as GET detail).

    Parameters:
        challenge_id: UUIDv7 of the challenge to mutate.
        payload: Validated :class:`ChallengeUpdate` body. Every field
            is optional; only the ones explicitly sent are applied.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        The updated challenge as :class:`ChallengeRead`.

    Raises:
        NotFoundError: When the target is not owned by the current
            user.
        HTTPException: 422 when the requested status transition is
            disallowed by the FSM, or the resulting
            ``(start_date, end_date)`` pair would violate
            ``start_date <= end_date``.
    """

    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return ChallengeRead.model_validate(challenge)

    if "status" in updates:
        _validate_status_transition(challenge.status, updates["status"])

    _validate_post_merge_dates(challenge, updates)

    for key, value in updates.items():
        setattr(challenge, key, value)

    await session.commit()
    await session.refresh(challenge)
    return ChallengeRead.model_validate(challenge)


@router.delete(
    "/{challenge_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hard-delete a challenge (409 when referenced by page_instances)",
)
async def delete_challenge(
    challenge_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Hard-delete the challenge or return 409 if any pages reference it.

    Per ADR-014 challenges use **hard** deletion — unlike templates,
    which soft-delete so historical pages keep their layout reference.
    Challenges are less entangled with historical data: the
    ``page_instances.challenge_id`` FK is nullable, so a page that was
    created inside a challenge can safely outlive the challenge as a
    standalone page — but only if the caller explicitly accepts that
    (i.e. deletes the page first). When page_instances still reference
    the challenge, we refuse with a 409 so the caller has to make the
    cleanup decision deliberately.

    Implementation detail: the DB enforces the constraint at the FK
    level (``ON DELETE RESTRICT``), so a naive
    ``session.delete(challenge)`` followed by ``commit`` would raise
    :class:`~sqlalchemy.exc.IntegrityError` and the shared handler in
    :mod:`daymark_api.core.errors` would collapse that to a generic
    409 ("Database constraint violated"). We pre-check with a
    ``SELECT COUNT(*)`` so the 409 carries a **specific**
    ``detail`` the frontend can surface directly. The IntegrityError
    path remains a safety net — e.g. for a race where a page_instance
    gets inserted after our COUNT but before our DELETE — but the
    common case produces the friendlier message.

    Cross-user access returns 404 (same existence-non-leak rule as
    GET / PATCH).

    Parameters:
        challenge_id: UUIDv7 of the challenge to delete.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session; committed on success.

    Returns:
        An empty :class:`~fastapi.Response` with status 204.

    Raises:
        NotFoundError: When the challenge does not exist for the
            current user.
        ConflictError: 409 when one or more :class:`PageInstance` rows
            still reference the challenge.
    """

    challenge = await _fetch_challenge_or_404(session, current_user, challenge_id)

    referencing_pages = await _count_referencing_page_instances(session, challenge.id)
    if referencing_pages > 0:
        raise ConflictError(
            "Cannot delete challenge with existing pages "
            f"(referenced by {referencing_pages} page_instance row(s))",
        )

    await session.delete(challenge)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _count_referencing_page_instances(
    session: AsyncSession,
    challenge_id: UUID,
) -> int:
    """Return the number of ``page_instances`` rows still pointing at ``challenge_id``.

    Used by the DELETE pre-check. ``SELECT COUNT(*)`` is adequate for
    v1 — page_instances are bounded by "days in a challenge" which is
    at most a few hundred per row — and keeps the logic obvious at the
    handler level. If this ever becomes a hot path we can replace it
    with an ``EXISTS`` probe, but correctness comes first.

    Parameters:
        session: Active :class:`AsyncSession`.
        challenge_id: UUIDv7 of the challenge under consideration.

    Returns:
        A non-negative integer.
    """

    stmt = (
        select(func.count())
        .select_from(PageInstance)
        .where(PageInstance.challenge_id == challenge_id)
    )
    result = await session.execute(stmt)
    return int(result.scalar_one())


def _validate_post_merge_dates(
    current: Challenge,
    updates: dict[str, Any],
) -> None:
    """Re-check ``start_date <= end_date`` after applying a partial PATCH.

    The schema-level guard on :class:`ChallengeUpdate` only fires when
    **both** dates are present in the payload. PATCHes that touch only
    one half of the pair can slip past that check and produce a row
    where ``end_date < start_date`` — we catch that here by merging
    the payload with the current row's values and comparing the final
    pair.

    Parameters:
        current: The ORM instance as it stands in the DB (pre-update).
        updates: The ``model_dump(exclude_unset=True)`` dict about to
            be applied.

    Raises:
        HTTPException: 422 when the resulting pair would violate the
            ordering rule.
    """

    new_start = updates.get("start_date", current.start_date)
    new_end = updates.get("end_date", current.end_date)
    if new_start is not None and new_end is not None and new_end < new_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be on or after start_date",
        )


async def _fetch_challenge_or_404(
    session: AsyncSession,
    user: User,
    challenge_id: UUID,
) -> Challenge:
    """Return the user-scoped challenge with ``challenge_id`` or raise 404.

    Private helper shared by every handler that operates on a single
    challenge. Mirrors the templates router's
    ``_fetch_template_or_404`` — centralizing the "select, scope to
    user, raise NotFound if missing" pattern means every route observes
    the same behavior and a cross-user request cannot accidentally
    succeed in one handler because someone forgot the user-scoping
    filter.

    Parameters:
        session: Active :class:`AsyncSession`.
        user: Auth-resolved :class:`User`.
        challenge_id: UUIDv7 to look up.

    Returns:
        The matched :class:`Challenge`.

    Raises:
        NotFoundError: When no row with that ID belongs to ``user``.
    """

    stmt = user_scoped_select(Challenge, user).where(Challenge.id == challenge_id)
    result = await session.execute(stmt)
    challenge = result.scalar_one_or_none()
    if challenge is None:
        raise NotFoundError("Challenge not found")
    return challenge


__all__ = ["router"]
