"""HTTP handler for the M10 ``api/landing`` domain.

Single endpoint:

* ``GET /api/v1/landing`` — returns the aggregated payload that powers
  the user's home page. One round-trip surfaces profile metadata,
  global stats across every challenge, the per-challenge cards, and
  the calendar heatmap.

Shared invariants (mirroring M2-M7 conventions):

1. **User-scoping.** The aggregation service queries with
   ``WHERE challenges.user_id = :user_id`` (see
   :func:`daymark_api.services.landing._build_user_query`). The
   router never reads a client-provided ``user_id`` — it comes from
   :func:`get_current_user` and the row is guaranteed by the startup
   seed.

2. **Single round-trip.** The handler is a thin wrapper around
   :func:`daymark_api.services.landing.build_landing_response`. The
   service eager-loads the full Challenge → PageInstance → (Scan,
   ItemResult, Template → TemplateItem) tree in one bounded JOIN
   plan, so the response is computed without N+1 round-trips.

3. **No request body.** The endpoint is GET-only. A ``window_days``
   query parameter controls the heatmap window (default 365,
   clamped to ``[7, 730]`` per design); any other query parameter is
   ignored by FastAPI (no schema enforces ``extra="forbid"`` on
   query strings, but the only declared parameter is the one we
   consume).

4. **Today is UTC server time.** The aggregation service uses
   :func:`datetime.date.today` (UTC) as the anchor; the router does
   not pass a custom ``today``. Tests can swap the service via
   monkeypatch but the production wire surface has no client-supplied
   anchor — that would let a caller probe future dates and pollute
   the heatmap.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.models.user import User
from daymark_api.schemas.landing import LandingResponse
from daymark_api.services.landing import (
    HEATMAP_WINDOW_DEFAULT,
    HEATMAP_WINDOW_MAX,
    HEATMAP_WINDOW_MIN,
    build_landing_response,
)

router = APIRouter(prefix="/landing", tags=["landing"])


@router.get(
    "",
    response_model=LandingResponse,
    summary="Aggregated payload for the user's home page",
)
async def get_landing(
    window_days: int = Query(
        default=HEATMAP_WINDOW_DEFAULT,
        ge=HEATMAP_WINDOW_MIN,
        le=HEATMAP_WINDOW_MAX,
        description=(
            "Number of calendar days included in the heatmap. "
            f"Defaults to {HEATMAP_WINDOW_DEFAULT}; clamped to "
            f"[{HEATMAP_WINDOW_MIN}, {HEATMAP_WINDOW_MAX}]."
        ),
    ),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> LandingResponse:
    """Return the aggregated landing payload for the current user.

    The handler delegates to
    :func:`daymark_api.services.landing.build_landing_response`,
    which:

    1. Eager-loads the full challenge tree owned by ``current_user``.
    2. Computes per-challenge ``current_streak`` (with the
       ``habit-rules-final`` two-day rule and terminal-freeze).
    3. Computes per-challenge decorative ``progress_percent``
       (good days / elapsed days, per ``habit-rules-final``).
    4. Aggregates the cross-challenge calendar heatmap (micro-average
       per day, days with no scan omitted).
    5. Computes the four ``GlobalStatsOut`` numbers, including
       ``best_streak_ever`` across abandoned challenges per the
       locked rule.
    6. Sorts the per-challenge cards (active by streak desc →
       completed by end_date desc → abandoned by end_date desc).

    Parameters:
        window_days: How many calendar days to include in the heatmap.
            Default: 365. Clamped at the FastAPI parameter layer.
        current_user: Auth-resolved :class:`User` (FastAPI dep).
        session: Request-scoped :class:`AsyncSession` (FastAPI dep).

    Returns:
        A :class:`LandingResponse` ready to ship.
    """

    return await build_landing_response(
        session=session,
        user=current_user,
        heatmap_window_days=window_days,
    )


__all__ = ["router"]
