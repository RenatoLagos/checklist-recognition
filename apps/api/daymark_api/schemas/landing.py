"""Pydantic schemas for the ``api/landing`` domain (M10).

This module pins the wire shape of the single endpoint shipped in
Milestone 10:

* ``GET /api/v1/landing`` — aggregated payload that powers the user's
  home page (``/``). One round-trip surfaces profile metadata, global
  stats across every challenge the user owns, the per-challenge cards,
  and the calendar heatmap.

Five response schemas live here, each with one job:

* :class:`ProfileOut` — profile-display fields read straight off the
  :class:`~daymark_api.models.user.User` ORM row. ``avatar_url`` and
  ``bio`` were added by migration 0008; ``display_name`` predates this
  milestone (initial schema). ``email`` is intentionally absent — v1
  is single-user and the email lives in settings, exposing it on a
  public landing payload would leak the user's identity for no UI gain.

* :class:`ChallengeCardOut` — the per-challenge card the dashboard
  renders. Mirrors the shape the FE expects: name, status, the date
  range, the **decorative** progress percentage (good days / elapsed
  days, see ``milestones/m10-profile-landing/habit-rules-final``), and
  the current streak (only meaningful for ``active`` challenges per
  the FINAL rules — terminal statuses always serialize as ``0``).

* :class:`GlobalStatsOut` — the four numbers the header shows
  (``total_challenges``, ``completed_count``, ``in_progress_count``,
  ``best_streak_ever``). ``best_streak_ever`` is the historical max
  current-streak across every challenge the user has ever owned,
  including ``abandoned`` ones (locked rule from
  ``habit-rules-final`` §"Best streak ever").

* :class:`HeatmapCellOut` — one cell of the GitHub-style calendar
  heatmap. ``date`` is an ISO date so the FE can render the month grid
  without a second parser; ``percent`` is the per-day percentage that
  drives the cell's color intensity. The list is **dense** (one entry
  per effective day; days with no scans are omitted, the FE renders
  the gap as the empty/grey state).

* :class:`LandingResponse` — the envelope. Inlines the four above so
  the wire contract is one round-trip, one shape. Order of the
  ``challenges`` list is fixed by the service per the locked
  spec/design rule (active-by-streak-desc, then completed-by-end_date-
  desc, then abandoned-by-end_date-desc).

Wire conventions:

* Every schema inherits from :class:`~daymark_api.schemas.common.ReadModel`
  so the handler can pass the aggregated ``LandingPayload`` dataclass
  (or ORM rows directly for the profile leg) into ``model_validate``
  without manual ``model_dump`` plumbing.

* UUIDs serialize as strings via :class:`uuid.UUID` typing — the FE
  treats them as opaque tokens.

* No request schemas in this module: the endpoint is GET-only and
  takes no query parameters. If a future milestone adds a date-range
  filter or a paginated heatmap, a strict request schema lands here
  alongside these.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import Field

from daymark_api.schemas.common import ChallengeStatus, ReadModel


class ProfileOut(ReadModel):
    """Profile-display block on the landing payload.

    Mirrors the three render-only columns on :class:`User`:
    ``display_name`` (initial schema), ``avatar_url`` and ``bio``
    (added by migration 0008). The single-user stub seed does not
    populate ``avatar_url`` or ``bio`` — both are NULLABLE at the DB
    level and serialize as ``null`` until a future edit endpoint ships.

    ``email`` is intentionally **not** on the wire. v1 is single-user
    and the email lives in :class:`Settings` (``DAYMARK_USER_EMAIL``);
    the landing payload is the user's home page, not an account
    settings page, so leaking it here would be a privacy regression
    with zero UI payoff.

    Attributes:
        display_name: Human-friendly name rendered as the page H1.
        avatar_url: Optional URL or local path to a profile image. The
            UI falls back to a placeholder when ``None``. Capped at
            1024 chars to match the DB column.
        bio: Optional free-form short description rendered under the
            name. ``None`` for fresh accounts (the seed leaves it NULL).
    """

    display_name: str = Field(..., max_length=255)
    avatar_url: str | None = Field(None, max_length=1024)
    bio: str | None = None


class ChallengeCardOut(ReadModel):
    """Per-challenge card on the landing payload.

    The shape the FE expects per :doc:`design`. Three decorative
    metrics live here:

    * ``progress_percent`` — DECORATIVE percentage of "good days" (per-
      day percent ≥ 70) out of total elapsed days from ``start_date``
      to ``min(today, end_date)``. Locked by ``habit-rules-final``
      §"Progress percentage". For ``completed`` challenges the
      denominator caps at ``end_date`` (frozen view); for ``abandoned``
      ones it likewise caps at the day the challenge was abandoned —
      both align with the binary core (rest days do not pad the
      denominator).
    * ``current_streak`` — consecutive good days going backward from
      today, with the two-day rule from ``habit-rules-final``
      §"Streak rule". Always ``0`` for terminal statuses (``completed``
      / ``abandoned``).
    * ``date_range`` is split into two columns at the wire so the FE
      can format them with locale-aware date helpers — collapsing the
      pair into a single string would force the API to commit to a
      locale.

    Attributes:
        id: UUIDv7 of the challenge.
        name: Short label (e.g. "Agua 30 días").
        status: One of ``active`` / ``completed`` / ``abandoned``.
            Reused literal from :mod:`schemas.common` so the closed
            set stays consistent across the API.
        progress_percent: 0–100 inclusive integer. DECORATIVE — the
            binary streak rule is the source of truth for "is the
            user on track?", this number is for the dashboard band.
            ``ge=0, le=100`` is enforced at the wire boundary so a
            future bug in the aggregation service surfaces as a 500
            via Pydantic instead of a silently negative percent.
        current_streak: Consecutive good days. ``ge=0``. Always
            ``0`` for ``completed`` / ``abandoned`` per the locked
            rule.
        start_date: ISO-8601 day the challenge began.
        end_date: ISO-8601 day the challenge ended; ``None`` while
            ``status == "active"`` (the column is NULL on the DB).
        total_days: Target challenge length, echoed from the ORM.
            Used by the FE to render "Day N of total_days" on the
            card without a second round-trip.
        recent_rest_days: Sorted ascending list of ISO-8601 dates of
            the skipped / below-threshold days the **two-day rule**
            forgave inside the active streak window. Empty for
            terminal statuses (``completed`` / ``abandoned``) — those
            challenges have no "active" rest days. Empty for active
            challenges where the streak walk never anchored on a
            good day. The FE renders a small "Rest day" badge when
            the list is non-empty, signalling "your streak survived
            a slip" — see ``sdd/followups/landing-rest-day-chip``.
            Computed by :func:`~daymark_api.services.landing._recent_rest_days`.
    """

    id: UUID
    name: str = Field(..., max_length=255)
    status: ChallengeStatus
    progress_percent: int = Field(..., ge=0, le=100)
    current_streak: int = Field(..., ge=0)
    start_date: date
    end_date: date | None = None
    total_days: int = Field(..., gt=0)
    recent_rest_days: list[date] = Field(
        default_factory=list,
        description=(
            "ISO-8601 dates of skipped / below-threshold days forgiven by "
            "the two-day rule inside the active streak window, sorted "
            "ascending. Empty for terminal statuses or when the streak "
            "walk never anchored on a good day."
        ),
    )


class GlobalStatsOut(ReadModel):
    """Header-band aggregate counts on the landing payload.

    Four numbers the header strip renders. Each is computed across
    every challenge the user owns (the user-scoping JOIN from
    :func:`~daymark_api.core.repo.user_scoped_select` already filters
    foreign rows out at the query layer).

    Attributes:
        total_challenges: Count of :class:`Challenge` rows owned by
            the user, regardless of status. ``ge=0`` because a
            negative count is always a bug.
        completed_count: Count where ``status == "completed"``.
        in_progress_count: Count where ``status == "active"``. Named
            ``in_progress`` (not ``active_count``) because the FE
            label says "in progress" — keeps the wire contract
            aligned with the rendered copy.
        best_streak_ever: Historical maximum of any challenge's
            current-streak, including ``abandoned`` ones (locked by
            ``habit-rules-final`` §"Best streak ever"). The
            aggregation walks every challenge end-to-end, computing
            the longest run of good days seen anywhere in the user's
            history.
    """

    total_challenges: int = Field(..., ge=0)
    completed_count: int = Field(..., ge=0)
    in_progress_count: int = Field(..., ge=0)
    best_streak_ever: int = Field(..., ge=0)


class HeatmapCellOut(ReadModel):
    """One cell of the calendar heatmap on the landing payload.

    Cells are emitted **only** for effective days (a day with at
    least one scan). Days with no scans are omitted from the list —
    the FE renders the gap as the empty / grey state. Backdated
    scans surface as cells dated to the page's ``iso_date``, not
    the scan's ``created_at`` — the heatmap measures "did the user
    fill in this day?", not "did the user upload anything today?".

    Attributes:
        date: ISO-8601 day this cell represents. Bounded to today
            (UTC server time) at the aggregation layer — pages with
            ``iso_date > today`` are clipped out, future days never
            appear on the heatmap.
        percent: 0–100 inclusive. Drives the cell's color
            intensity. Computed as ``checked_count / total_count``
            where the totals come from the :class:`TemplateItem`
            rows that the page's template references.
    """

    date: date
    percent: int = Field(..., ge=0, le=100)


class LandingResponse(ReadModel):
    """Top-level envelope for ``GET /api/v1/landing``.

    One round-trip, one shape. The four nested objects are computed
    by :func:`~daymark_api.services.landing.build_landing_payload`
    in a single bounded query plan (eager-loaded ORM walk per
    :doc:`design`).

    The ``challenges`` list ORDER is locked by the spec/design:

    1. ``active`` challenges first, sorted by ``current_streak``
       descending (ties broken by ``start_date`` descending so the
       newest active challenge comes first).
    2. ``completed`` challenges next, sorted by ``end_date``
       descending (most recently finished first).
    3. ``abandoned`` challenges last, sorted by ``end_date``
       descending (most recently abandoned first).

    A challenge with no ``end_date`` cannot be terminal (the FSM
    pins ``end_date`` at status transition); the sort never sees a
    NULL on the terminal legs.

    Attributes:
        profile: Profile-display block (avatar / display_name /
            bio).
        global_stats: Four-number header band aggregates.
        challenges: Ordered list of per-challenge cards.
        heatmap: Dense list of effective-day cells (one per day with
            at least one scan, sorted by date ascending so the FE
            can build the month grid in O(n) without a re-sort).
    """

    profile: ProfileOut
    global_stats: GlobalStatsOut
    challenges: list[ChallengeCardOut]
    heatmap: list[HeatmapCellOut]


__all__ = [
    "ChallengeCardOut",
    "GlobalStatsOut",
    "HeatmapCellOut",
    "LandingResponse",
    "ProfileOut",
]
