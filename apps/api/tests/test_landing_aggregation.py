"""Unit tests for the M10 landing aggregation helpers (Batch 2).

These tests cover the **pure-Python** helpers added in Batch 2 of the
M10 daymark-profile-landing change:

* :func:`_best_streak_in_history` and :func:`_best_streak_ever` —
  the cross-challenge historical max streak (INCLUDES abandoned per
  ``habit-rules-final``).
* :func:`_challenge_progress` — the locked progress formula
  (``good_days / elapsed_days``, OVERRIDES the specs' micro-average).
* :func:`_heatmap_cells` — cross-challenge micro-average per day,
  windowed to the last N days, days with no data OMITTED.
* :func:`_ordering` — active-by-streak-desc → completed-by-end-desc
  → abandoned-by-end-desc.

The helpers have no DB or HTTP dependencies, so the tests run as
plain ``pytest`` units. The :func:`build_landing_response`
orchestrator and the :func:`_build_user_query` helper are exercised
by the integration tests in ``test_landing_endpoint.py`` (which need
a real DB).
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from daymark_api.schemas.landing import ChallengeCardOut
from daymark_api.services.landing import (
    HEATMAP_WINDOW_DEFAULT,
    DayCounts,
    DayPercents,
    _best_streak_ever,
    _best_streak_in_history,
    _challenge_progress,
    _heatmap_cells,
    _ordering,
)

# A fixed "today" anchor so every test reads the same date math.
_TODAY = date(2026, 4, 27)


# ---------------------------------------------------------------------------
# _best_streak_in_history
# ---------------------------------------------------------------------------


def test_best_streak_in_history_empty_window_returns_zero() -> None:
    """A challenge with no good days returns 0."""

    streak = _best_streak_in_history(
        day_percents={},
        start_date=_TODAY - timedelta(days=10),
        end_date=_TODAY,
    )
    assert streak == 0


def test_best_streak_in_history_single_good_day_returns_one() -> None:
    """One good day in the whole window returns 1."""

    start = _TODAY - timedelta(days=5)
    percents: DayPercents = {start + timedelta(days=2): 100}
    streak = _best_streak_in_history(
        day_percents=percents,
        start_date=start,
        end_date=_TODAY,
    )
    assert streak == 1


def test_best_streak_in_history_two_chains_returns_max() -> None:
    """When two chains exist, the longer one wins.

    Pattern (oldest→newest, 11 days): G G G _ _ G G G G G _ → two
    chains: 3 days then 5 days. Best = 5.
    """

    start = _TODAY - timedelta(days=10)
    days = [start + timedelta(days=i) for i in range(11)]
    pattern = "GGG__GGGGG_"
    percents: DayPercents = {}
    for d, ch in zip(days, pattern, strict=True):
        if ch == "G":
            percents[d] = 100

    streak = _best_streak_in_history(
        day_percents=percents,
        start_date=start,
        end_date=_TODAY,
    )
    assert streak == 5, f"Expected 5 (longest chain in two-chain pattern); got {streak}"


def test_best_streak_in_history_two_day_rule_within_chain() -> None:
    """A single forgiven gap extends the chain (calendar span).

    Pattern: G G G _ G G G → one gap forgiven → 7-day calendar span.
    """

    start = _TODAY - timedelta(days=6)
    days = [start + timedelta(days=i) for i in range(7)]
    pattern = "GGG_GGG"
    percents: DayPercents = {}
    for d, ch in zip(days, pattern, strict=True):
        if ch == "G":
            percents[d] = 100

    streak = _best_streak_in_history(
        day_percents=percents,
        start_date=start,
        end_date=_TODAY,
    )
    assert streak == 7, f"Expected 7 (one forgiven gap in 7-day window); got {streak}"


def test_best_streak_in_history_includes_terminal_history() -> None:
    """Best streak in history does NOT freeze on terminal status.

    The helper takes only ``day_percents``, ``start_date``, and
    ``end_date`` — there's no ``status`` parameter on purpose. The
    ``best_streak_ever`` aggregator uses this exact property to
    INCLUDE abandoned challenges per habit-rules-final.
    """

    start = _TODAY - timedelta(days=4)
    days = [start + timedelta(days=i) for i in range(5)]
    percents: DayPercents = {d: 100 for d in days}

    # Even though we conceptually treat this as an abandoned
    # challenge, the helper has no way to know — and that's the
    # point. Returns 5.
    streak = _best_streak_in_history(
        day_percents=percents,
        start_date=start,
        end_date=days[-1],
    )
    assert streak == 5


# ---------------------------------------------------------------------------
# _best_streak_ever
# ---------------------------------------------------------------------------


def test_best_streak_ever_empty_input_returns_zero() -> None:
    """User with zero challenges → best_streak_ever = 0."""

    assert _best_streak_ever(challenge_inputs=[]) == 0


def test_best_streak_ever_takes_max_across_challenges() -> None:
    """Returns the longest streak across every challenge."""

    start_a = _TODAY - timedelta(days=10)
    days_a = [start_a + timedelta(days=i) for i in range(11)]
    a_percents: DayPercents = {d: 100 for d in days_a[:3]}  # 3-day chain

    start_b = _TODAY - timedelta(days=20)
    days_b = [start_b + timedelta(days=i) for i in range(21)]
    b_percents: DayPercents = {d: 100 for d in days_b[:8]}  # 8-day chain

    best = _best_streak_ever(
        challenge_inputs=[
            (a_percents, start_a, days_a[-1]),
            (b_percents, start_b, days_b[-1]),
        ],
    )
    assert best == 8


def test_best_streak_ever_includes_abandoned_challenges() -> None:
    """Abandoned challenges contribute their historical max.

    The helper takes any (day_percents, start, end) tuple — there's
    no status filter — so abandoned/completed/active all participate.
    This pins the locked rule from habit-rules-final §"Best streak
    ever" against accidental status-based filtering.
    """

    # The "abandoned" challenge had a 12-day chain in its history.
    abandoned_start = _TODAY - timedelta(days=20)
    abandoned_end = _TODAY - timedelta(days=8)
    abandoned_percents: DayPercents = {
        abandoned_start + timedelta(days=i): 100 for i in range(12)
    }

    # The "active" challenge has a humble 2-day chain.
    active_start = _TODAY - timedelta(days=2)
    active_percents: DayPercents = {
        _TODAY: 100,
        _TODAY - timedelta(days=1): 100,
    }

    best = _best_streak_ever(
        challenge_inputs=[
            (abandoned_percents, abandoned_start, abandoned_end),
            (active_percents, active_start, _TODAY),
        ],
    )
    assert best == 12, (
        f"Expected 12 (the abandoned challenge's historical max must "
        f"contribute); got {best}. The terminal-freeze of "
        "_current_streak must NOT bleed into best_streak_ever."
    )


# ---------------------------------------------------------------------------
# _challenge_progress (the FORMULA OVERRIDE — see habit-rules-final)
# ---------------------------------------------------------------------------


def test_challenge_progress_empty_returns_zero() -> None:
    """No good days, but elapsed days exist → progress = 0."""

    progress = _challenge_progress(
        day_percents={},
        today=_TODAY,
        start_date=_TODAY - timedelta(days=4),  # 5 elapsed days
        end_date=None,
    )
    assert progress == 0


def test_challenge_progress_all_good_returns_hundred() -> None:
    """5 good days out of 5 elapsed days → 100%."""

    start = _TODAY - timedelta(days=4)
    percents: DayPercents = {start + timedelta(days=i): 100 for i in range(5)}

    progress = _challenge_progress(
        day_percents=percents,
        today=_TODAY,
        start_date=start,
        end_date=None,
    )
    assert progress == 100


def test_challenge_progress_half_good_returns_fifty() -> None:
    """3 good days out of 6 elapsed days → 50%.

    Days: today (G), -1 (G), -2 (G), -3 (skipped), -4 (skipped), -5 (skipped).
    Note: 3 good / 6 elapsed = 50%, regardless of the streak status
    (the formula is good_days / elapsed_days, not the micro-average
    of percent values).
    """

    start = _TODAY - timedelta(days=5)
    percents: DayPercents = {
        _TODAY: 100,
        _TODAY - timedelta(days=1): 100,
        _TODAY - timedelta(days=2): 100,
        # day -3, -4, -5 missing (skipped)
    }

    progress = _challenge_progress(
        day_percents=percents,
        today=_TODAY,
        start_date=start,
        end_date=None,
    )
    assert progress == 50, f"Expected 50% (3 good / 6 elapsed); got {progress}"


def test_challenge_progress_below_threshold_does_not_count_as_good() -> None:
    """Below-threshold days do NOT count as good days.

    Pattern: G(100), G(80), B(50), G(100) over 4 elapsed days.
    Good days: 3 (the three >=70). Formula: 3/4 = 75%.
    NOT the micro-average (100+80+50+100)/4=82.5 → would be the WRONG formula.
    """

    start = _TODAY - timedelta(days=3)
    percents: DayPercents = {
        start: 100,
        start + timedelta(days=1): 80,
        start + timedelta(days=2): 50,  # below threshold
        _TODAY: 100,
    }

    progress = _challenge_progress(
        day_percents=percents,
        today=_TODAY,
        start_date=start,
        end_date=None,
    )
    # Locked formula (habit-rules-final): good_days / elapsed_days.
    # 3 good days / 4 elapsed days = 75%.
    assert progress == 75, (
        f"Expected 75 (good_days/elapsed_days = 3/4); got {progress}. "
        "If the test sees a value like 82 or 83, the implementation "
        "is using the SPECS' micro-average instead of habit-rules-final's "
        "good_days/elapsed_days override."
    )


def test_challenge_progress_caps_at_end_date_for_completed() -> None:
    """Completed challenges freeze the denominator at end_date.

    Challenge ran days 0..4 (5 days). Today is day 10. The
    denominator must be 5 (not 11) — completed challenges show a
    frozen view of their final day.
    """

    start = _TODAY - timedelta(days=10)
    end = _TODAY - timedelta(days=6)  # 5-day window: days 0..4

    percents: DayPercents = {
        start + timedelta(days=i): 100 for i in range(5)
    }  # all 5 good

    progress = _challenge_progress(
        day_percents=percents,
        today=_TODAY,
        start_date=start,
        end_date=end,
    )
    assert progress == 100, (
        f"Expected 100% for a completed challenge with all good days "
        f"(5/5); got {progress}. Denominator is not capping at end_date."
    )


def test_challenge_progress_active_challenge_zero_elapsed_returns_zero() -> None:
    """Active challenge with start_date == today and no scan → 0%.

    Single elapsed day, no good day. Formula: 0/1 = 0. Avoids
    a confusing "100%" when the challenge is technically in
    progress but no scan exists yet.
    """

    progress = _challenge_progress(
        day_percents={},
        today=_TODAY,
        start_date=_TODAY,  # zero days elapsed (single-day window)
        end_date=None,
    )
    assert progress == 0


def test_challenge_progress_future_start_date_returns_zero() -> None:
    """Defensive: start_date > today → 0% (no division by zero)."""

    progress = _challenge_progress(
        day_percents={},
        today=_TODAY,
        start_date=_TODAY + timedelta(days=5),
        end_date=None,
    )
    assert progress == 0


def test_challenge_progress_today_clipped_to_end_date_when_end_in_past() -> None:
    """Active challenge bug-defense: end_date in past with status active.

    Per the FSM, end_date should only be set on terminal status, but
    the helper is robust to active+end_date by capping at min(today,
    end_date). This is the same path the completed-challenge test
    exercises but with a tighter window.
    """

    start = _TODAY - timedelta(days=10)
    end = _TODAY - timedelta(days=2)

    percents: DayPercents = {
        start + timedelta(days=i): 100 for i in range(9)  # 9-day chain
    }

    progress = _challenge_progress(
        day_percents=percents,
        today=_TODAY,
        start_date=start,
        end_date=end,
    )
    # Window: start..end = 9 days. 9 good / 9 elapsed = 100.
    assert progress == 100


# ---------------------------------------------------------------------------
# _heatmap_cells
# ---------------------------------------------------------------------------


def test_heatmap_cells_empty_returns_empty_list() -> None:
    """No day_counts → empty heatmap."""

    cells = _heatmap_cells(day_counts={}, today=_TODAY)
    assert cells == []


def test_heatmap_cells_omits_days_with_no_data() -> None:
    """Days NOT in day_counts are NOT in the result.

    Locked semantics: days with no scans are GREY/empty, not 0%.
    The frontend renders the gap; the API omits the cell entirely.
    """

    day_a = _TODAY - timedelta(days=2)
    day_b = _TODAY  # day -1 (yesterday) intentionally missing
    counts: DayCounts = {
        day_a: (3, 5),  # 60%
        day_b: (5, 5),  # 100%
    }

    cells = _heatmap_cells(day_counts=counts, today=_TODAY, window_days=10)
    dates = [c.date for c in cells]
    assert _TODAY - timedelta(days=1) not in dates, (
        "Yesterday must be omitted from the heatmap (no scan that day). "
        "If present, the implementation is filling gap days with 0% "
        "instead of leaving them out."
    )
    assert day_a in dates
    assert day_b in dates
    assert len(cells) == 2


def test_heatmap_cells_micro_average_across_challenges() -> None:
    """Two challenges on the same day fold into one cell via micro-average.

    Day has (8/10) + (5/5) → micro-average = 13/15 = 87% (rounded
    from 86.66...). NOT the macro-average of 90%.
    """

    counts: DayCounts = {
        _TODAY: (8 + 5, 10 + 5),  # combined 13/15 = 86.67
    }

    cells = _heatmap_cells(day_counts=counts, today=_TODAY)
    assert len(cells) == 1
    assert cells[0].percent == 87, (
        f"Expected 87 (rounded 13/15 micro-average); got {cells[0].percent}"
    )


def test_heatmap_cells_filters_future_dates() -> None:
    """Future-dated entries are dropped, not rendered.

    Defensive: the orchestrator should clip future dates upstream,
    but the helper double-checks so a misconfigured caller can't
    leak future days.
    """

    future = _TODAY + timedelta(days=3)
    counts: DayCounts = {
        future: (5, 5),
        _TODAY: (3, 5),
    }

    cells = _heatmap_cells(day_counts=counts, today=_TODAY)
    dates = [c.date for c in cells]
    assert future not in dates
    assert _TODAY in dates


def test_heatmap_cells_window_limits_oldest_visible_day() -> None:
    """Days older than today - (window_days - 1) are dropped.

    Window_days=7 means we keep today + 6 prior days.
    """

    counts: DayCounts = {
        _TODAY - timedelta(days=10): (5, 5),  # outside 7-day window
        _TODAY - timedelta(days=6): (5, 5),  # boundary inclusive
        _TODAY: (5, 5),
    }

    cells = _heatmap_cells(day_counts=counts, today=_TODAY, window_days=7)
    dates = [c.date for c in cells]
    assert _TODAY - timedelta(days=10) not in dates
    assert _TODAY - timedelta(days=6) in dates
    assert _TODAY in dates


def test_heatmap_cells_sorts_ascending() -> None:
    """Cells emerge oldest → newest so the FE can render in O(n)."""

    counts: DayCounts = {
        _TODAY: (5, 5),
        _TODAY - timedelta(days=2): (3, 5),
        _TODAY - timedelta(days=5): (2, 5),
    }

    cells = _heatmap_cells(day_counts=counts, today=_TODAY)
    assert cells == sorted(cells, key=lambda c: c.date)


def test_heatmap_cells_zero_total_emits_zero_percent() -> None:
    """Page with no template items renders as 0% (not omitted)."""

    counts: DayCounts = {_TODAY: (0, 0)}
    cells = _heatmap_cells(day_counts=counts, today=_TODAY)
    assert len(cells) == 1
    assert cells[0].percent == 0


# ---------------------------------------------------------------------------
# _ordering
# ---------------------------------------------------------------------------


def _make_card(
    *,
    status: str,
    current_streak: int = 0,
    start_date: date = _TODAY,
    end_date: date | None = None,
    name: str = "ch",
) -> ChallengeCardOut:
    """Helper to build a :class:`ChallengeCardOut` with sensible defaults."""

    return ChallengeCardOut(
        id=uuid4(),
        name=name,
        status=status,
        progress_percent=0,
        current_streak=current_streak,
        start_date=start_date,
        end_date=end_date,
        total_days=30,
    )


def test_ordering_active_first_then_completed_then_abandoned() -> None:
    """Status groups partition the result in the locked order."""

    cards = [
        _make_card(status="abandoned", end_date=_TODAY - timedelta(days=1), name="ab"),
        _make_card(status="active", current_streak=1, name="ac"),
        _make_card(status="completed", end_date=_TODAY - timedelta(days=1), name="co"),
    ]

    ordered = _ordering(cards)
    statuses = [c.status for c in ordered]
    assert statuses == ["active", "completed", "abandoned"]


def test_ordering_active_sorted_by_streak_desc() -> None:
    """Within active group, higher streak comes first."""

    cards = [
        _make_card(status="active", current_streak=3, name="three"),
        _make_card(status="active", current_streak=10, name="ten"),
        _make_card(status="active", current_streak=5, name="five"),
    ]

    ordered = _ordering(cards)
    streaks = [c.current_streak for c in ordered]
    assert streaks == [10, 5, 3]


def test_ordering_active_tie_broken_by_start_date_desc() -> None:
    """Equal streaks → the newer (later start_date) challenge first."""

    cards = [
        _make_card(
            status="active",
            current_streak=5,
            start_date=_TODAY - timedelta(days=10),
            name="older",
        ),
        _make_card(
            status="active",
            current_streak=5,
            start_date=_TODAY - timedelta(days=2),
            name="newer",
        ),
    ]

    ordered = _ordering(cards)
    assert ordered[0].name == "newer"
    assert ordered[1].name == "older"


def test_ordering_completed_sorted_by_end_date_desc() -> None:
    """Most recently completed challenge comes first."""

    cards = [
        _make_card(
            status="completed",
            end_date=_TODAY - timedelta(days=20),
            name="oldest",
        ),
        _make_card(
            status="completed",
            end_date=_TODAY - timedelta(days=2),
            name="newest",
        ),
        _make_card(
            status="completed",
            end_date=_TODAY - timedelta(days=10),
            name="middle",
        ),
    ]

    ordered = _ordering(cards)
    names = [c.name for c in ordered]
    assert names == ["newest", "middle", "oldest"]


def test_ordering_abandoned_sorted_by_end_date_desc() -> None:
    """Abandoned challenges follow the same end_date desc rule."""

    cards = [
        _make_card(
            status="abandoned",
            end_date=_TODAY - timedelta(days=15),
            name="early",
        ),
        _make_card(
            status="abandoned",
            end_date=_TODAY - timedelta(days=3),
            name="late",
        ),
    ]

    ordered = _ordering(cards)
    assert ordered[0].name == "late"
    assert ordered[1].name == "early"


def test_ordering_does_not_mutate_input() -> None:
    """The helper returns a new list; the caller's list keeps its order."""

    original = [
        _make_card(status="abandoned", end_date=_TODAY, name="a"),
        _make_card(status="active", current_streak=1, name="b"),
    ]
    snapshot = list(original)

    _ordering(original)

    assert original == snapshot, "_ordering must not mutate the input list"


def test_ordering_empty_list_returns_empty_list() -> None:
    """No challenges → empty ordered list."""

    assert _ordering([]) == []


# ---------------------------------------------------------------------------
# Heatmap window default sanity
# ---------------------------------------------------------------------------


def test_heatmap_default_window_is_one_year() -> None:
    """The default heatmap window is 365 days (per design)."""

    assert HEATMAP_WINDOW_DEFAULT == 365
