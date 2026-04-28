"""Aggregation service for ``GET /api/v1/landing`` (M10).

This module owns the **business logic** of the landing payload — the
streak rule, the per-day percent calculation, the "good day"
classifier, and the orchestrator that walks eager-loaded ORM rows
and produces the typed payload the router serializes.

Three concerns are separated by file structure:

* **This module** holds pure-Python helpers that take plain inputs
  (dates, percentages, statuses) and return plain outputs. The bulk
  of every helper is unit-testable without a DB or HTTP fixture; the
  one orchestrator (:func:`build_landing_response`) is the single
  function that depends on an :class:`AsyncSession` because it is
  the seam where the eager-loaded query lives.

* :mod:`daymark_api.routers.landing` (Phase 3) handles
  the request lifecycle: parse → call service → serialize.
  The router calls :func:`build_landing_response`, which opens the
  eager-loaded query, walks the rows, and returns the
  :class:`LandingResponse` schema directly.

* :mod:`daymark_api.schemas.landing` holds the wire schemas that
  back the response envelope. The orchestrator returns the Pydantic
  schemas directly so the router stays a thin parse/serialize
  shell — no second model_validate trip.

Design notes (locked by ``milestones/m10-profile-landing/habit-rules-final``):

* **Binary streak core with two-day rule.** A "good day" is an
  effective day (≥ 1 scan) with ``percent >= STREAK_THRESHOLD_PERCENT``.
  A single skipped day is forgiven; two consecutive skipped days
  break the streak. See :func:`_current_streak`.

* **Progress percentage formula.** ``good_days_count /
  elapsed_days_count`` where ``elapsed_days_count`` is the calendar
  span from ``start_date`` to ``min(today, end_date)`` inclusive.
  This is the formula from ``habit-rules-final``, NOT the
  micro-average originally drafted in the specs.

* **Best streak ever.** Cross-challenge maximum of every challenge's
  longest historical good-day run (with the two-day rule applied),
  INCLUDING ``abandoned`` and ``completed`` challenges. The current
  streak helper short-circuits to 0 for terminals; the historical
  scan helper :func:`_best_streak_in_history` does NOT.

* **Heatmap cells.** Cross-challenge micro-average percent per day
  over the most recent ``window_days`` calendar days. Days with no
  effective page (no scan on any of the user's challenges that day)
  are OMITTED from the response — the FE renders the absent cell
  as the empty / grey state. Future-dated pages are clipped at
  today (UTC server time).

* **Backdate repair.** Scans uploaded retroactively for an earlier
  date show up via the same ``page_instance.iso_date`` column the
  forward path uses, so the per-day percent map naturally reflects
  the corrected history without a separate code path.

* **Today is UTC server time.** ``iso_date`` is clipped to
  :func:`datetime.date.today` (UTC) before any aggregation.

The constants and type aliases below live here (not in
:mod:`daymark_api.schemas.common`) because they are **business
rules**, not wire-shape constraints. The day classifier reads
``STREAK_THRESHOLD_PERCENT`` directly; if a future milestone
shifts the threshold, this is the single place to bump.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import cast

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.models.challenge import Challenge
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.template import Template
from daymark_api.models.user import User
from daymark_api.schemas.common import ChallengeStatus
from daymark_api.schemas.landing import (
    ChallengeCardOut,
    GlobalStatsOut,
    HeatmapCellOut,
    LandingResponse,
    ProfileOut,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


STREAK_THRESHOLD_PERCENT: int = 70
"""Percent threshold for the binary "good day" classification.

Locked by ``milestones/m10-profile-landing/habit-rules-final`` after
the user reviewed Atomic Habits + Lally et al. + Duolingo / Strava
patterns. A page where the checked-item percentage is >= 70 counts
as a "good day"; below the threshold counts as "effective but
non-good" and behaves the same as a missing day for streak
purposes (it bumps the gap counter, doesn't anchor a chain).

This module is the single source of truth for the threshold —
the day classifier (:func:`_is_good_day`) is the only consumer,
and shifts in the threshold value require no other edits.
"""


HEATMAP_WINDOW_DEFAULT: int = 365
"""Default number of calendar days included in the heatmap.

Locked by the M10 design (``configurable per design [7, 730]``).
The router exposes the window via a ``window_days`` query parameter
clamped to the same range; this module exposes the default for
direct service-level callers.
"""

HEATMAP_WINDOW_MIN: int = 7
"""Lower bound for the heatmap window (one week)."""

HEATMAP_WINDOW_MAX: int = 730
"""Upper bound for the heatmap window (two years)."""


# Terminal challenge statuses — current streak is forced to 0 because
# the challenge is no longer accumulating days. ``best_streak_ever``
# (computed by :func:`_best_streak_in_history`) DOES count history
# from terminal challenges, but ``_current_streak`` returns 0 for them
# so the FE never shows "you have a 12-day streak on your abandoned
# challenge" — that's product-confusing.
_TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "abandoned"})


# ---------------------------------------------------------------------------
# Type aliases
# ---------------------------------------------------------------------------


DayPercents = dict[date, int]
"""Map from ISO date to the integer percentage of items checked on
that day's :class:`PageInstance`.

Days with no scan are absent from the map (they bump the gap
counter when the streak walk reaches them, but they don't carry a
percent because there's no scan to compute one from).

Percent values are integer-valued (rounded by the orchestrator before
being placed in the map) and bounded to ``0 <= p <= 100``. Helpers
in this module trust those invariants without re-validating — the
orchestrator is the gatekeeper.
"""


DayCounts = dict[date, tuple[int, int]]
"""Map from ISO date to ``(checked_count, total_count)`` aggregated
across every effective page on that day for the user.

Used as the input to :func:`_heatmap_cells`: the heatmap is a
cross-challenge view, so two challenges that both have a page on the
same day contribute to the same cell. The micro-average is computed
as ``sum(checked) / sum(total) * 100`` so a day with two pages of
(8/10) and (5/5) renders at ``13/15 = 86%``, not the macro average
of ``(80 + 100) / 2 = 90%``.

Days with no entry are OMITTED from the heatmap output entirely —
the FE renders the gap as the empty / grey "no data" state.
"""


# ---------------------------------------------------------------------------
# Per-day percent + classifier
# ---------------------------------------------------------------------------


def _compute_day_percent(
    *,
    iso_date: date,
    today: date,
    has_scan: bool,
    checked_count: int,
    total_count: int,
) -> int | None:
    """Return the integer percent for one ``iso_date``, or ``None`` if absent.

    A day is **effective** when at least one :class:`Scan` exists for
    its :class:`PageInstance` (``has_scan=True``). Effective days
    return an integer percentage between 0 and 100 inclusive,
    rounded toward the nearest integer (banker's rounding via
    :func:`round`). Non-effective days return ``None`` — the streak
    walk treats those as gaps.

    The ``iso_date > today`` clip is applied here so the orchestrator
    cannot accidentally leak future-dated pages into the streak
    calculation by feeding them in the same map. UTC server time is
    authoritative; the caller is responsible for passing
    ``today = date.today()`` (or, in tests, the desired anchor) so
    this function stays pure.

    Parameters:
        iso_date: The day this page covers (``page_instance.iso_date``).
        today: The anchor day for the streak calculation. Pages with
            ``iso_date > today`` return ``None`` regardless of scan
            state — they belong to the future and cannot be evaluated.
        has_scan: Whether at least one scan exists for the page.
            Pre-resolution scans (NULL ``page_instance_id``) do not
            count — the orchestrator filters those out before
            building the input.
        checked_count: Number of checked :class:`ItemResult` rows on
            the page (i.e. ``value_bool=True``).
        total_count: Number of active :class:`TemplateItem` rows on
            the page's template version. Zero means "no items
            possible" — return 0 (an empty checklist is trivially
            0% complete; this lines up with the FE's empty-state
            rendering).

    Returns:
        An integer percent in ``[0, 100]`` for effective days, or
        ``None`` for skipped / future days.
    """

    # Future days never participate in any aggregation. Drops here so
    # the streak walk's "iterate from today backward" loop is
    # naturally bounded by data.
    if iso_date > today:
        return None

    # Skipped day (no scan) — return None so the streak walk can
    # treat it as a gap. has_scan=True with checked_count=0 is a
    # **different** condition (effective but non-good); that case
    # falls through to the percent calc below.
    if not has_scan:
        return None

    # Defensive: an empty checklist is 0%. Avoids a ZeroDivisionError
    # if a template ships with no active items (legitimate in v1 if
    # every item was soft-deleted, edge-case but real).
    if total_count <= 0:
        return 0

    # Clamp the ratio to [0, 100]. ``checked_count`` should never
    # exceed ``total_count`` (the upsert is keyed by template_item_id
    # so duplicates are impossible per uq_item_results_page_item),
    # but the clamp protects against a future invariant break.
    raw = (checked_count / total_count) * 100
    pct = int(round(raw))
    if pct < 0:
        return 0
    if pct > 100:
        return 100
    return pct


def _is_good_day(percent: int | None) -> bool:
    """Classify a per-day percent as "good" (binary streak input).

    A good day requires:

    * The day is **effective** — i.e. ``percent`` is not ``None``
      (skipped days are never good).
    * The percent meets the threshold — ``percent >= STREAK_THRESHOLD_PERCENT``
      (locked at 70 by ``habit-rules-final``).

    Returns:
        True if the day counts toward streak / progress; False otherwise.
        Skipped days (``percent is None``) and below-threshold days
        both return False — they behave identically for streak
        purposes (gap-counter bumps), the distinction matters only
        for the heatmap which renders them differently.
    """

    if percent is None:
        return False
    return percent >= STREAK_THRESHOLD_PERCENT


# ---------------------------------------------------------------------------
# Streak rule (THE critical helper)
# ---------------------------------------------------------------------------


def _current_streak(
    *,
    day_percents: DayPercents,
    today: date,
    start_date: date,
    status: str,
) -> int:
    """Compute the current streak per ``habit-rules-final``'s two-day rule.

    Walks backward from ``today``, day by day, counting the **calendar
    span** from today to the most recent good day reached before the
    streak breaks. The streak breaks when the walk hits two consecutive
    non-good days (skipped or below-threshold).

    Locked examples from ``habit-rules-final`` §"Streak rule"::

        G G G _ G G  →  6   (one gap forgiven)
        G G G _ _ G  →  1   (two consecutive gaps broke the streak)

    where ``G`` is a good day, ``_`` is a skipped day, and the
    rightmost position is **today**.

    Algorithm:

    1. Terminal challenges (status ∈ ``{"completed", "abandoned"}``)
       always return 0 — terminal status freezes the current streak
       to zero regardless of historical good days. ``best_streak_ever``
       (computed by :func:`_best_streak_in_history`) is the metric
       that surfaces those historical highs.

    2. Walk a date pointer from ``today`` backward day-by-day,
       stopping at ``start_date`` (the challenge's first day).

    3. Track ``gap_run`` (consecutive non-good days seen since the
       last good day) and ``last_good_offset`` (number of days
       backward from today to the most recent good day reached so
       far; ``None`` if no good day has been seen yet).

    4. For each day ``d``:

       * If ``_is_good_day(day_percents.get(d))`` — reset gap_run to
         0, update ``last_good_offset`` to the current offset.
       * Otherwise — increment gap_run. If ``gap_run >= 2`` the
         streak is broken; return ``last_good_offset + 1`` (or 0 if
         no good day ever anchored).

    5. If the walk reaches ``start_date`` without breaking, return
       ``last_good_offset + 1`` (the calendar span from today to the
       earliest counted good day). Days before ``start_date`` are
       not part of this challenge.

    The "calendar span" semantics is what produces ``6`` for
    ``G G G _ G G`` even though only 5 ``G`` days are counted: the
    forgiven gap day is part of the span, just not anchoring the
    chain. This matches Duolingo's "freeze day" model and is the
    interpretation the FE renders ("you have a 6-day streak").

    Parameters:
        day_percents: Map from ``iso_date`` to integer percent.
            Built by the orchestrator from eager-loaded ORM rows.
            Days absent from the map are treated as
            skipped (gap_run bump, no anchor).
        today: Anchor day. Pages with ``iso_date > today`` should
            already have been clipped out by the orchestrator; this
            helper does NOT re-validate. Pass ``date.today()`` in
            production, the test anchor in unit tests.
        start_date: The challenge's first day. The walk stops here
            so streaks never reach into pre-challenge history (a
            different challenge or pre-existing scan rows in dev
            data must not contaminate this one).
        status: Challenge status string (one of ``active``,
            ``completed``, ``abandoned``). Terminal statuses force
            the result to 0; only ``active`` performs the walk.

    Returns:
        The current streak length in days, ``>= 0``. Always 0 for
        terminal statuses or when no good day was reached before the
        walk broke.
    """

    # ---- 1. Terminal status short-circuit. -----------------------------
    # Per ``habit-rules-final`` §"Streak rule": terminal statuses freeze
    # current_streak to 0. ``best_streak_ever`` lives in a separate
    # aggregator that DOES walk terminal-challenge history.
    if status in _TERMINAL_STATUSES:
        return 0

    # Defensive: a malformed challenge with start_date > today has no
    # active days yet. Walking would either iterate zero times or
    # iterate backward indefinitely; short-circuit to 0 instead.
    if start_date > today:
        return 0

    # ---- 2. Walk backward from today, day-by-day. ---------------------
    # ``offset`` is the number of days back from today (offset=0 IS
    # today). ``last_good_offset`` is the largest offset for which
    # ``day_percents`` reported a good day; ``None`` until the first
    # good day is seen. ``gap_run`` is the count of consecutive
    # non-good days seen since the most recent good day (or since
    # the start of the walk if no good day has been reached yet).
    offset = 0
    gap_run = 0
    last_good_offset: int | None = None

    # The walk's upper bound: number of days from start_date to today
    # inclusive. ``(today - start_date).days`` is 0 when they're the
    # same day, so add 1 to make the loop inclusive of start_date.
    days_in_window = (today - start_date).days + 1

    while offset < days_in_window:
        # Compute the date we're inspecting. Subtracting offset from
        # today walks backward; offset=0 is today, offset=1 is
        # yesterday, etc.
        cursor_date = today.fromordinal(today.toordinal() - offset)
        is_good = _is_good_day(day_percents.get(cursor_date))

        if is_good:
            # Anchor a (possibly extended) chain at this offset. The
            # gap-counter resets — a forgiven gap before this day
            # doesn't carry forward to the next walk step.
            gap_run = 0
            last_good_offset = offset
        else:
            # Skipped or below-threshold. Bump the gap counter; if
            # this is the second consecutive non-good day, the chain
            # is broken and we stop walking.
            gap_run += 1
            if gap_run >= 2:
                # Break: do NOT include this offset's day in the
                # streak span. The committed streak is the calendar
                # span from today to the last good day we reached.
                break

        offset += 1

    # ---- 3. Compute the streak span. ----------------------------------
    # Calendar span from today (offset 0) to the most recent good day
    # we walked: ``last_good_offset + 1`` (because offset 0 is today
    # itself, so a good day at offset 0 alone is a 1-day streak).
    # If we never saw a good day before the break, the streak is 0.
    if last_good_offset is None:
        return 0
    return last_good_offset + 1


# ---------------------------------------------------------------------------
# Recent rest days (active-streak rest-day chip)
# ---------------------------------------------------------------------------


def _recent_rest_days(
    *,
    day_percents: DayPercents,
    today: date,
    start_date: date,
    status: str,
) -> list[date]:
    """Return the dates of forgiven rest days inside the active streak.

    Companion to :func:`_current_streak`. Whereas ``_current_streak``
    returns just the streak length, this helper returns the **dates**
    of the skipped / below-threshold days the two-day rule forgave
    inside that same backward walk. The FE uses the list to render a
    "your streak survived a slip" badge on the per-challenge card —
    positive UX signal, NOT an error.

    Semantics: a "rest day" here is a non-good day inside the active
    streak window — i.e. a day that the backward walk reached AFTER
    anchoring on at least one good day, AND before the walk broke
    (two consecutive non-good days).

    Algorithm:

    1. Terminal challenges return ``[]`` — they have no "active"
       streak, so the concept of an in-progress rest day doesn't
       apply. ``best_streak_in_history`` does NOT surface rest days
       (intentionally — historical max is a count, not a slip log).

    2. Walk a date pointer from ``today`` backward, day-by-day,
       stopping at ``start_date``.

    3. Track ``gap_run`` (consecutive non-good days seen since the
       last good day) and ``anchored`` (whether the walk has reached
       at least one good day yet).

    4. For each day ``d``:

       * If good day → reset ``gap_run`` to 0; mark ``anchored``.
       * If non-good day:

         - If already anchored AND ``gap_run < 2`` → this is a
           **forgiven rest day**. Record the date. Bump gap_run.
         - If ``gap_run >= 2`` → STOP walking. The streak is broken;
           further history is not "current".
         - If not yet anchored → bump gap_run only. Pre-anchor
           non-good days are not rest days; they're just the trailing
           edge of a never-started streak.

    5. Return the recorded dates **sorted ascending** so the FE shows
       the oldest first. The walk records them newest-first because
       it walks backward; the sort flips that. (Empty list when no
       slips were forgiven.)

    Note on the "two consecutive break" stop condition: when
    ``gap_run >= 2`` the walk halts BEFORE recording the second gap,
    so a pattern like ``G G G _ _ G`` (today=G, then two consecutive
    skipped days, then a streak before that) records zero rest days
    inside the active streak window — only today's G is on the active
    chain, and there are no forgiven days between today and itself.

    Parameters:
        day_percents: Map from ``iso_date`` to integer percent. Same
            input shape :func:`_current_streak` consumes.
        today: Anchor day. Pages with ``iso_date > today`` should
            already have been clipped out by the orchestrator.
        start_date: The challenge's first day; the walk stops here.
        status: Challenge status. Terminal statuses
            (``completed`` / ``abandoned``) short-circuit to ``[]``.

    Returns:
        List of forgiven-rest-day dates, sorted ascending (oldest
        first). Empty for terminal statuses, malformed inputs
        (``start_date > today``), or active challenges where no
        forgiven slip occurred.
    """

    # ---- 1. Terminal status short-circuit. -----------------------------
    # Terminal challenges have no "active" rest days by definition —
    # they're not on a streak the user is currently extending.
    if status in _TERMINAL_STATUSES:
        return []

    # Defensive: malformed challenge with start_date > today has no
    # active days yet, so no rest days either.
    if start_date > today:
        return []

    # ---- 2. Walk backward from today, day-by-day. ---------------------
    rest_days: list[date] = []
    offset = 0
    gap_run = 0
    anchored = False

    days_in_window = (today - start_date).days + 1

    while offset < days_in_window:
        cursor_date = today.fromordinal(today.toordinal() - offset)
        is_good = _is_good_day(day_percents.get(cursor_date))

        if is_good:
            gap_run = 0
            anchored = True
        else:
            gap_run += 1
            if gap_run >= 2:
                # Streak broken — stop BEFORE recording the second
                # gap. The first of the pair (recorded on the previous
                # iteration when gap_run was 1) was speculatively
                # added if we were anchored; pop it back off because
                # in hindsight it wasn't forgiven, it was the start
                # of the break.
                if rest_days and anchored:
                    # The most recently recorded rest day is the
                    # FIRST gap of the now-detected two-gap break.
                    # Remove it so we don't surface a "rest day" that
                    # actually broke the chain.
                    last_recorded = rest_days[-1]
                    if last_recorded == cursor_date + timedelta(days=1):
                        rest_days.pop()
                break
            # gap_run is 1 here — only forgiven if we already
            # anchored on a good day later in the walk. Pre-anchor
            # non-good days are the trailing edge of a never-started
            # streak, not a slip mid-streak.
            if anchored:
                rest_days.append(cursor_date)

        offset += 1

    # ---- 3. Sort ascending so the FE can render oldest-first. ---------
    rest_days.sort()
    return rest_days


# ---------------------------------------------------------------------------
# Best streak (historical scan, INCLUDING terminal challenges)
# ---------------------------------------------------------------------------


def _best_streak_in_history(
    *,
    day_percents: DayPercents,
    start_date: date,
    end_date: date,
) -> int:
    """Return the longest two-day-rule streak found in this challenge's history.

    Companion to :func:`_current_streak`. Where ``_current_streak``
    walks backward from ``today`` and freezes terminal statuses to 0,
    this helper walks the WHOLE challenge window forward from
    ``start_date`` to ``end_date`` and returns the longest streak it
    can find anywhere — irrespective of status.

    The same two-day rule applies: a good day extends the chain, a
    single non-good day is forgiven, two consecutive non-good days
    break the chain. Each broken chain's calendar span (from the
    chain's first good day to its last good day, inclusive of the
    forgiven gap) is a candidate; the helper returns the maximum.

    Used by :func:`_best_streak_ever` to compute the user's
    historical max across every challenge they've ever owned —
    abandoned, completed, and active alike.

    Parameters:
        day_percents: Map from ``iso_date`` to integer percent for
            this challenge only (the orchestrator builds one map per
            challenge; cross-challenge aggregation happens at the
            outer layer).
        start_date: The challenge's first day. The walk starts here.
        end_date: The challenge's last day (inclusive). For active
            challenges, the orchestrator passes ``min(today,
            challenge.end_date or today)`` so the walk doesn't
            reach into the future.

    Returns:
        The longest streak length in days seen in this challenge's
        history, ``>= 0``. ``0`` when no good day appears anywhere in
        the window.
    """

    # Defensive: a window where start > end has no days to walk.
    if start_date > end_date:
        return 0

    best = 0
    cursor = start_date
    one_day = timedelta(days=1)

    # Track the in-progress chain: ``chain_start_offset`` is the
    # offset (from start_date) of the first good day in the current
    # chain; ``last_good_offset`` is the offset of the most recent
    # good day. ``gap_run`` is the count of consecutive non-good days
    # since the last good day. None for chain_start means "no chain
    # in progress" — we're either at the very beginning of the walk
    # or we just broke a chain and haven't anchored a new one yet.
    chain_start_offset: int | None = None
    last_good_offset: int | None = None
    gap_run = 0

    offset = 0
    while cursor <= end_date:
        is_good = _is_good_day(day_percents.get(cursor))

        if is_good:
            if chain_start_offset is None:
                # First good day of a fresh chain.
                chain_start_offset = offset
            last_good_offset = offset
            gap_run = 0
        else:
            gap_run += 1
            if gap_run >= 2 and chain_start_offset is not None:
                # Chain broke — commit the candidate span (last good
                # day - first good day + 1) and reset.
                assert last_good_offset is not None
                candidate = last_good_offset - chain_start_offset + 1
                if candidate > best:
                    best = candidate
                chain_start_offset = None
                last_good_offset = None
                gap_run = 0
                # Note: gap_run is reset to 0 here on purpose. The
                # chain has ended; the next good day starts fresh.

        cursor += one_day
        offset += 1

    # End of walk: an in-progress chain that never broke is still a
    # candidate.
    if chain_start_offset is not None and last_good_offset is not None:
        candidate = last_good_offset - chain_start_offset + 1
        if candidate > best:
            best = candidate

    return best


def _best_streak_ever(
    *,
    challenge_inputs: Iterable[tuple[DayPercents, date, date]],
) -> int:
    """Cross-challenge historical max of the two-day-rule streak.

    Locked by ``milestones/m10-profile-landing/habit-rules-final``
    §"Best streak ever": INCLUDES abandoned and completed challenges.
    The aggregator scans every challenge end-to-end via
    :func:`_best_streak_in_history` and returns the maximum value
    seen across all of them.

    Parameters:
        challenge_inputs: Iterable of ``(day_percents, start_date,
            end_date)`` tuples — one entry per challenge the user
            owns. The orchestrator builds these from the eager-loaded
            ORM rows (see :func:`build_landing_response`).

    Returns:
        The longest streak ever observed across every challenge,
        ``>= 0``. ``0`` when the user has zero challenges or no good
        days anywhere.
    """

    best = 0
    for day_percents, start_date, end_date in challenge_inputs:
        candidate = _best_streak_in_history(
            day_percents=day_percents,
            start_date=start_date,
            end_date=end_date,
        )
        if candidate > best:
            best = candidate
    return best


# ---------------------------------------------------------------------------
# Per-challenge progress
# ---------------------------------------------------------------------------


def _challenge_progress(
    *,
    day_percents: DayPercents,
    today: date,
    start_date: date,
    end_date: date | None,
) -> int:
    """Per-challenge decorative progress percent.

    Locked formula from ``milestones/m10-profile-landing/habit-rules-final``
    §"Progress percentage" (this OVERRIDES the micro-average draft
    in the specs):

        progress = good_days_count / elapsed_days_count

    where:

    * ``elapsed_days_count`` = calendar days from ``start_date`` to
      ``min(today, end_date)`` inclusive. For active challenges with
      ``end_date is None``, the upper bound is ``today``. For
      completed / abandoned challenges, ``end_date`` is set and caps
      the denominator (frozen view).
    * ``good_days_count`` = days where ``_is_good_day(percent)``
      returns True (i.e. percent >= 70 AND the day is effective).

    Edge cases:

    * Empty challenge (no scans yet, ``day_percents`` empty) → 0.
    * Active challenge starting today (``elapsed = 1``, no scan yet)
      → 0 (the denominator is 1 but the numerator is 0).
    * Active challenge with ``start_date > today`` (defensive
      malformed-input guard, e.g. a challenge created with a future
      start) → 0. The walk has zero elapsed days so the result would
      otherwise be a ZeroDivisionError.
    * Result rounded to the nearest integer (banker's rounding via
      :func:`round`). The wire schema enforces ``0 <= p <= 100``, so
      a defensive clamp is applied.

    The result is **decorative** — the FE uses it for a progress
    band on the per-challenge card, but the binary streak rule is
    the source of truth for "is the user on track?".

    Parameters:
        day_percents: Map from ``iso_date`` to integer percent for
            this challenge.
        today: Anchor day; ``min(today, end_date)`` caps the window.
        start_date: First day of the challenge.
        end_date: Last day of the challenge or ``None`` while
            ``status == 'active'``.

    Returns:
        Integer percent in ``[0, 100]``. ``0`` when no elapsed days
        have passed or when no good days have happened yet.
    """

    # Determine the upper bound of the window. For terminal
    # challenges, end_date is set and the denominator freezes there;
    # for active challenges, today is the cap.
    window_end = today if end_date is None else min(today, end_date)

    # Defensive: a challenge whose start_date hasn't passed yet has
    # no elapsed days. Return 0 instead of dividing by zero.
    if start_date > window_end:
        return 0

    # Calendar days from start_date to window_end INCLUSIVE: add 1
    # because (today - today).days == 0 but a one-day window has 1
    # elapsed day.
    elapsed_days_count = (window_end - start_date).days + 1
    if elapsed_days_count <= 0:
        # Defensive fallback. Should be unreachable given the guard
        # above, but keeps the function total.
        return 0

    # Count good days inside the window. We walk the window day-by-day
    # rather than iterating ``day_percents.items()`` because a
    # ``day_percents`` entry could in theory carry an iso_date that
    # falls outside [start_date, window_end] (e.g. a backdated scan
    # whose iso_date is wrong); the walk anchors us to the bounded
    # window.
    one_day = timedelta(days=1)
    cursor = start_date
    good_days = 0
    while cursor <= window_end:
        if _is_good_day(day_percents.get(cursor)):
            good_days += 1
        cursor += one_day

    raw = (good_days / elapsed_days_count) * 100
    pct = int(round(raw))
    if pct < 0:
        return 0
    if pct > 100:
        return 100
    return pct


# ---------------------------------------------------------------------------
# Heatmap
# ---------------------------------------------------------------------------


def _heatmap_cells(
    *,
    day_counts: DayCounts,
    today: date,
    window_days: int = HEATMAP_WINDOW_DEFAULT,
) -> list[HeatmapCellOut]:
    """Cross-challenge micro-average percent per day, last ``window_days``.

    The heatmap is a single global view (NOT per-challenge): two
    challenges with effective pages on the same day fold into the
    same cell via micro-average — ``sum(checked) / sum(total) * 100``.
    A day with one page ``8/10`` (80%) plus another ``5/5`` (100%)
    renders as ``13/15 = 87%``, not the macro-average of 90%.

    Days with no entry in ``day_counts`` (no scans on any of the
    user's challenges that day) are OMITTED from the result — the
    FE renders the absence as the empty / grey state. Days with a
    page but no template items (``total_count == 0``) emit a 0%
    cell so the user can still see "you scanned today" even if the
    template is empty.

    Future-dated entries in ``day_counts`` are filtered out — pages
    with ``iso_date > today`` are noise, not signal. The window
    starts ``window_days - 1`` days before today and runs through
    today inclusive (``window_days`` calendar days total).

    Parameters:
        day_counts: Map from ``iso_date`` to ``(checked_count,
            total_count)`` aggregated cross-challenge for the user.
            Built by :func:`_aggregate_day_counts` from the
            eager-loaded ORM rows.
        today: Anchor day; pages with ``iso_date > today`` are
            ignored.
        window_days: How many calendar days to include in the heatmap.
            Defaults to :data:`HEATMAP_WINDOW_DEFAULT` (365). The
            router clamps to ``[HEATMAP_WINDOW_MIN, HEATMAP_WINDOW_MAX]``
            before calling this helper.

    Returns:
        Sorted list of :class:`HeatmapCellOut` (oldest → newest) for
        every effective day in the window. May be empty.
    """

    # Defensive: the router should clamp before calling, but a
    # negative or zero window would produce a malformed range.
    if window_days <= 0:
        return []

    # The window: ``window_days`` calendar days ending at today
    # (inclusive). For window_days=1 we get only today; for
    # window_days=365 we get a full year.
    window_start = today - timedelta(days=window_days - 1)

    cells: list[HeatmapCellOut] = []
    for iso_date, (checked, total) in day_counts.items():
        # Skip future-dated entries (defensive — the orchestrator
        # filters these out, but we don't trust callers).
        if iso_date > today:
            continue
        # Skip entries outside the window.
        if iso_date < window_start:
            continue
        # Compute the micro-average percent for this day.
        if total <= 0:
            pct = 0
        else:
            raw = (checked / total) * 100
            pct = int(round(raw))
            if pct < 0:
                pct = 0
            if pct > 100:
                pct = 100
        cells.append(HeatmapCellOut(date=iso_date, percent=pct))

    # Sort ascending by date so the FE can render the month grid in
    # O(n) without re-sorting. The schema docstring promises this
    # order.
    cells.sort(key=lambda c: c.date)
    return cells


def _aggregate_day_counts(
    *,
    challenges: Iterable[Challenge],
    today: date,
) -> DayCounts:
    """Sum ``(checked, total)`` per ISO date across every effective page.

    Walks every page on every challenge (the eager-loaded relationship
    chain), filters to **effective** pages (≥ 1 scan AND ``iso_date <=
    today``), and aggregates a tuple of ``(checked_count,
    total_count)`` per date. Pages on the same date from different
    challenges fold together so the heatmap is a global view.

    The total is the count of ACTIVE template items on each page's
    template. Inactive items (``is_active=False``) are filtered out
    so the percentage matches what the user actually sees on the
    printed page.

    Parameters:
        challenges: Iterable of :class:`Challenge` instances with
            ``page_instances``, ``page_instances.scans``,
            ``page_instances.item_results``, ``page_instances.template``,
            and ``page_instances.template.items`` already
            eager-loaded.
        today: Anchor day; pages with ``iso_date > today`` are
            silently dropped.

    Returns:
        Map from ``iso_date`` to ``(checked_count, total_count)``.
        Empty when no effective pages exist.
    """

    counts: DayCounts = {}

    for challenge in challenges:
        for page in challenge.page_instances:
            # Only effective pages contribute. Pre-resolution scans
            # (NULL page_instance_id) attach to the user, not the
            # page, so they never appear in this list — the
            # eager-loaded ``page.scans`` is already filtered to
            # post-resolution rows by definition of the relationship.
            if not page.scans:
                continue
            # Future-dated pages don't pollute the heatmap.
            if page.iso_date > today:
                continue

            checked_count = sum(1 for ir in page.item_results if ir.value_bool)
            # Same snapshot rule as _build_day_percents: page.item_results is
            # the per-render snapshot, page.template.items is the live state.
            # With weekday-mask filtering on items, the live state can diverge
            # from what was actually rendered for this iso_date.
            total_count = len(page.item_results)

            existing = counts.get(page.iso_date)
            if existing is None:
                counts[page.iso_date] = (checked_count, total_count)
            else:
                counts[page.iso_date] = (
                    existing[0] + checked_count,
                    existing[1] + total_count,
                )

    return counts


# ---------------------------------------------------------------------------
# Per-challenge day_percents
# ---------------------------------------------------------------------------


def _build_day_percents(
    *,
    challenge: Challenge,
    today: date,
) -> DayPercents:
    """Build the per-day percent map for ONE challenge.

    Walks the eager-loaded ``challenge.page_instances`` rows and emits
    one ``DayPercents`` entry per effective day. A page with no scans
    is omitted so the streak walk treats it as a gap. Future-dated
    pages are clipped via :func:`_compute_day_percent`.

    Parameters:
        challenge: A :class:`Challenge` with ``page_instances``,
            ``page_instances.scans``, ``page_instances.item_results``,
            ``page_instances.template``, and
            ``page_instances.template.items`` eager-loaded.
        today: Anchor day. Pages with ``iso_date > today`` are
            clipped.

    Returns:
        Map from ``iso_date`` to integer percent for every effective
        day in this challenge.
    """

    out: DayPercents = {}
    for page in challenge.page_instances:
        has_scan = bool(page.scans)
        checked = sum(1 for ir in page.item_results if ir.value_bool)
        # Use the page's own item_results as the denominator — they are the
        # snapshot of items evaluated at render time. Reading
        # ``page.template.items`` would inflate ``total`` if the template's
        # items changed after this page was rendered (template_version is
        # pinned per ADR-025; current template.items is not the snapshot).
        total = len(page.item_results)
        pct = _compute_day_percent(
            iso_date=page.iso_date,
            today=today,
            has_scan=has_scan,
            checked_count=checked,
            total_count=total,
        )
        if pct is not None:
            out[page.iso_date] = pct
    return out


# ---------------------------------------------------------------------------
# Ordering
# ---------------------------------------------------------------------------


def _ordering(cards: list[ChallengeCardOut]) -> list[ChallengeCardOut]:
    """Sort challenge cards per the locked spec/design ordering rule.

    1. ``active`` challenges first, sorted by ``current_streak``
       descending (ties broken by ``start_date`` descending so the
       newest active challenge comes first).
    2. ``completed`` challenges next, sorted by ``end_date``
       descending (most recently finished first).
    3. ``abandoned`` challenges last, sorted by ``end_date``
       descending (most recently abandoned first).

    Active challenges have ``end_date is None`` per the FSM, so the
    sort key for the active group uses ``current_streak`` and
    ``start_date``. The terminal groups have ``end_date`` set
    (the FSM pins it at status transition), so the sort never sees a
    NULL on the terminal legs.

    Parameters:
        cards: Unordered list of :class:`ChallengeCardOut`.

    Returns:
        New list in the locked order. Input list is not mutated.
    """

    active = [c for c in cards if c.status == "active"]
    completed = [c for c in cards if c.status == "completed"]
    abandoned = [c for c in cards if c.status == "abandoned"]

    # Active: streak desc; tie-break by start_date desc (newest active
    # challenge first when streaks tie). Negative ordinals make larger
    # values sort first under Python's default ascending sort.
    active.sort(
        key=lambda c: (-c.current_streak, -c.start_date.toordinal()),
    )

    # Completed: end_date desc. end_date is guaranteed non-NULL by FSM.
    completed.sort(
        key=lambda c: -(c.end_date.toordinal() if c.end_date else 0),
    )

    # Abandoned: end_date desc.
    abandoned.sort(
        key=lambda c: -(c.end_date.toordinal() if c.end_date else 0),
    )

    return active + completed + abandoned


# ---------------------------------------------------------------------------
# Eager-load query
# ---------------------------------------------------------------------------


def _build_user_query(user: User) -> Select[tuple[Challenge]]:
    """Build the eager-loaded query for one user's full challenge tree.

    Single bounded JOIN per user via :func:`selectinload` chain.
    Loads:

    * ``Challenge`` rows owned by the user.
    * ``Challenge.page_instances`` for each.
    * ``PageInstance.scans`` (used as the "is this an effective day?"
      sentinel — the orchestrator only checks ``bool(page.scans)``,
      it does not iterate scan attributes).
    * ``PageInstance.item_results`` (used to count checked items —
      only ``value_bool`` is read).
    * ``PageInstance.template`` + ``Template.items`` (used to count
      active template items as the percent denominator).

    The result is a list of fully-hydrated :class:`Challenge` objects
    that the orchestrator can walk with no extra DB round-trips.

    Parameters:
        user: The auth-resolved :class:`User`.

    Returns:
        A SQLAlchemy ``Select`` statement. The caller executes it
        against an :class:`AsyncSession`.
    """

    return (
        select(Challenge)
        .where(Challenge.user_id == user.id)
        .options(
            selectinload(Challenge.page_instances)
            .selectinload(PageInstance.scans),
            selectinload(Challenge.page_instances)
            .selectinload(PageInstance.item_results),
            selectinload(Challenge.page_instances)
            .selectinload(PageInstance.template)
            .selectinload(Template.items),
        )
    )


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


async def build_landing_response(
    *,
    session: AsyncSession,
    user: User,
    today: date | None = None,
    heatmap_window_days: int = HEATMAP_WINDOW_DEFAULT,
) -> LandingResponse:
    """Single entrypoint that produces the full ``LandingResponse``.

    The router calls this function once per request. It:

    1. Issues the eager-loaded query (:func:`_build_user_query`) to
       fetch every challenge + every page + every scan + every item
       result + every template item the user owns, in one bounded
       round-trip.
    2. Builds a per-challenge ``day_percents`` map via
       :func:`_build_day_percents`.
    3. Computes the per-challenge ``current_streak`` (with terminal
       freeze) and decorative ``progress_percent`` (good days /
       elapsed days).
    4. Aggregates cross-challenge ``day_counts`` and emits the
       heatmap cells.
    5. Computes the four ``GlobalStatsOut`` numbers, including
       ``best_streak_ever`` via :func:`_best_streak_ever`.
    6. Sorts the per-challenge cards via :func:`_ordering`.
    7. Returns the assembled :class:`LandingResponse`.

    Parameters:
        session: Active :class:`AsyncSession` (request-scoped).
        user: The auth-resolved :class:`User`.
        today: Optional anchor day. Defaults to ``date.today()`` (UTC
            server time). Tests can pin a specific anchor.
        heatmap_window_days: How many days the heatmap covers.
            Defaults to :data:`HEATMAP_WINDOW_DEFAULT`. The router
            clamps to ``[HEATMAP_WINDOW_MIN, HEATMAP_WINDOW_MAX]``
            before calling.

    Returns:
        Fully populated :class:`LandingResponse` ready to ship.
    """

    if today is None:
        today = date.today()

    # ---- 1. Eager-loaded fetch. ---------------------------------------
    stmt = _build_user_query(user)
    result = await session.execute(stmt)
    challenges: list[Challenge] = list(result.scalars().unique().all())

    # ---- 2 + 3. Per-challenge cards. ----------------------------------
    cards: list[ChallengeCardOut] = []
    # Snapshot per-challenge inputs for the cross-challenge best-streak-ever
    # walk. Each entry: (day_percents, start_date, history_end_date).
    history_inputs: list[tuple[DayPercents, date, date]] = []

    for challenge in challenges:
        day_percents = _build_day_percents(challenge=challenge, today=today)

        # Current streak honors the terminal-freeze rule.
        current = _current_streak(
            day_percents=day_percents,
            today=today,
            start_date=challenge.start_date,
            status=challenge.status,
        )

        # Decorative progress percent — good days / elapsed days.
        progress = _challenge_progress(
            day_percents=day_percents,
            today=today,
            start_date=challenge.start_date,
            end_date=challenge.end_date,
        )

        # Forgiven rest days inside the active streak window — empty
        # for terminal statuses by design (see helper docstring).
        rest_days = _recent_rest_days(
            day_percents=day_percents,
            today=today,
            start_date=challenge.start_date,
            status=challenge.status,
        )

        # The DB-level CHECK constraint ``ck_challenges_status``
        # restricts ``challenge.status`` to the same values as the
        # :class:`ChallengeStatus` Literal — but the ORM column is
        # typed as ``Mapped[str]``. Cast at the boundary so mypy
        # sees the narrower type the wire schema expects.
        cards.append(
            ChallengeCardOut(
                id=challenge.id,
                name=challenge.name,
                status=cast(ChallengeStatus, challenge.status),
                progress_percent=progress,
                current_streak=current,
                start_date=challenge.start_date,
                end_date=challenge.end_date,
                total_days=challenge.total_days,
                recent_rest_days=rest_days,
            ),
        )

        # For best_streak_ever: terminal challenges get their full
        # history scanned (the helper does NOT freeze terminals).
        # The history window for active challenges is bounded by
        # today; for terminal ones, by end_date or today, whichever
        # is earlier (defensive against a future-dated end_date).
        history_end = (
            today
            if challenge.end_date is None
            else min(challenge.end_date, today)
        )
        history_inputs.append(
            (day_percents, challenge.start_date, history_end),
        )

    # ---- 4. Cross-challenge heatmap. ----------------------------------
    day_counts = _aggregate_day_counts(challenges=challenges, today=today)
    heatmap = _heatmap_cells(
        day_counts=day_counts,
        today=today,
        window_days=heatmap_window_days,
    )

    # ---- 5. Global stats. ---------------------------------------------
    total_challenges = len(challenges)
    completed_count = sum(1 for c in challenges if c.status == "completed")
    in_progress_count = sum(1 for c in challenges if c.status == "active")
    best_streak = _best_streak_ever(challenge_inputs=history_inputs)

    global_stats = GlobalStatsOut(
        total_challenges=total_challenges,
        completed_count=completed_count,
        in_progress_count=in_progress_count,
        best_streak_ever=best_streak,
    )

    # ---- 6. Order the cards. ------------------------------------------
    ordered_cards = _ordering(cards)

    # ---- 7. Assemble. -------------------------------------------------
    profile = ProfileOut.model_validate(user)

    return LandingResponse(
        profile=profile,
        global_stats=global_stats,
        challenges=ordered_cards,
        heatmap=heatmap,
    )


__all__ = [
    "DayCounts",
    "DayPercents",
    "HEATMAP_WINDOW_DEFAULT",
    "HEATMAP_WINDOW_MAX",
    "HEATMAP_WINDOW_MIN",
    "STREAK_THRESHOLD_PERCENT",
    "_aggregate_day_counts",
    "_best_streak_ever",
    "_best_streak_in_history",
    "_build_day_percents",
    "_build_user_query",
    "_challenge_progress",
    "_compute_day_percent",
    "_current_streak",
    "_heatmap_cells",
    "_is_good_day",
    "_ordering",
    "_recent_rest_days",
    "build_landing_response",
]
