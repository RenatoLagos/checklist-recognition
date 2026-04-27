"""Unit tests for the M10 streak helper :func:`_current_streak`.

These tests pin the **two-day rule** locked by
``milestones/m10-profile-landing/habit-rules-final``: ONE skipped
day is forgiven, TWO consecutive skipped days break the chain.

The two canonical examples FROM the locked rule MUST pass at all
times — they are the regression guard against any "simplification"
of the algorithm that would drop the forgiveness or count it twice::

    G G G _ G G  →  6   (one gap forgiven, calendar span)
    G G G _ _ G  →  1   (two consecutive gaps broke the streak)

The helper is pure-Python (no DB, no I/O) so these tests run as
plain ``pytest`` unit tests, no async / DB / lifespan plumbing
needed. They live in the same ``tests/`` directory as the
integration tests because the project doesn't split unit and
integration tests into separate trees — the asyncio mode is
``auto`` so synchronous tests just run synchronously.

Backdate-repair coverage (``test_backdated_scan_repairs_streak``) is
the second tier: a scan uploaded retroactively for an earlier date
should fix the streak on the next aggregation pass. We model that
by mutating the ``day_percents`` map between two calls — the helper
re-computes from the current input each time, so the repair path is
the natural consequence of the design (no special "repair" branch
to test, just a new run with the corrected data).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from daymark_api.services.landing import (
    STREAK_THRESHOLD_PERCENT,
    DayPercents,
    _current_streak,
)


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


# A fixed "today" anchor so the tests are reproducible. Any date works;
# this one is the milestone's scaffold date so the test reads naturally
# alongside the SDD docs.
_ANCHOR_TODAY = date(2026, 4, 27)


def _build_percents(
    *,
    pattern: str,
    today: date = _ANCHOR_TODAY,
    good_percent: int = 100,
    bad_percent: int = 30,
) -> tuple[DayPercents, date]:
    """Build a ``DayPercents`` map from a left-to-right pattern string.

    The pattern reads **oldest → newest**, matching the
    ``habit-rules-final`` examples (``G G G _ G G`` means the leftmost
    G is the earliest day, the rightmost G is today).

    Each character is one of:

    * ``G`` — good day (percent set to ``good_percent``, default 100,
      well above the locked 70 threshold).
    * ``B`` — effective but non-good day (percent set to
      ``bad_percent``, default 30, well below the threshold). Behaves
      identically to a skipped day for streak purposes — exercises the
      "below-threshold also bumps the gap counter" path.
    * ``_`` — skipped day (no entry in the map; the helper treats
      missing keys as gaps).

    Spaces in the pattern are ignored so the test reads naturally
    ("G G G _ G G").

    Returns the map plus the inferred ``start_date`` (= today − (n − 1)
    days) so the caller can pass both into ``_current_streak`` without
    arithmetic noise in the test body.
    """

    chars = [c for c in pattern if c != " "]
    n = len(chars)
    assert n > 0, "Pattern must have at least one day"

    # Pattern reads oldest → newest, so the leftmost char is the
    # earliest day; the rightmost char is today. Translate each
    # position into a date by walking back from today.
    percents: DayPercents = {}
    for i, ch in enumerate(chars):
        # Position 0 (leftmost) is the oldest day = today - (n-1)
        # days back. Position n-1 (rightmost) is today.
        days_back = (n - 1) - i
        d = today - timedelta(days=days_back)
        if ch == "G":
            percents[d] = good_percent
        elif ch == "B":
            percents[d] = bad_percent
        elif ch == "_":
            # Skipped — leave d out of the map. The helper's
            # ``day_percents.get(d)`` returns None and ``_is_good_day``
            # classifies it as not-good, bumping the gap counter.
            pass
        else:
            raise ValueError(
                f"Unknown pattern character {ch!r}. Use G, B, or _."
            )

    start_date = today - timedelta(days=n - 1)
    return percents, start_date


# ---------------------------------------------------------------------------
# 4.1 — Two-day rule canonical examples (the load-bearing tests)
# ---------------------------------------------------------------------------


def test_two_day_rule_one_gap_forgiven_returns_six() -> None:
    """``G G G _ G G`` → streak = 6.

    The locked example from ``habit-rules-final`` §"Streak rule".
    Reads oldest → newest; one skipped day in the middle is forgiven
    (single gap < 2), so the streak spans all 6 calendar days from
    today (rightmost G) backward to the leftmost G. The forgiven gap
    contributes to the span even though it isn't a good day itself.
    """

    percents, start_date = _build_percents(pattern="G G G _ G G")

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 6, (
        f"Expected streak=6 for 'G G G _ G G' (one gap forgiven); "
        f"got {streak}. The two-day rule is broken."
    )


def test_two_day_rule_two_gaps_break_returns_one() -> None:
    """``G G G _ _ G`` → streak = 1.

    The locked example from ``habit-rules-final`` §"Streak rule".
    Two consecutive skipped days (positions -1 and -2 from today)
    break the streak; only today (rightmost G) is on the active
    chain. Anything before the break is **best_streak_ever**
    territory, not current_streak.
    """

    percents, start_date = _build_percents(pattern="G G G _ _ G")

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 1, (
        f"Expected streak=1 for 'G G G _ _ G' (two consecutive gaps "
        f"broke the chain); got {streak}. The two-day rule is broken "
        "in the wrong direction (forgiving too much)."
    )


# ---------------------------------------------------------------------------
# 4.1 — Edge cases (the safety net)
# ---------------------------------------------------------------------------


def test_empty_history_returns_zero() -> None:
    """No good days at all → streak = 0.

    A challenge with no scans (or only below-threshold scans) has no
    chain to count. The helper must not return a "potential" streak
    of 1 just because the walk visits one day.
    """

    # ``today == start_date`` — single-day window — but the only day
    # is skipped (no entry in the map). Streak must be 0 because no
    # good day was ever reached.
    streak = _current_streak(
        day_percents={},
        today=_ANCHOR_TODAY,
        start_date=_ANCHOR_TODAY,
        status="active",
    )

    assert streak == 0, (
        f"Expected streak=0 for an empty history; got {streak}."
    )


def test_single_good_day_today_returns_one() -> None:
    """Today good, nothing else → streak = 1.

    The minimum viable streak. A challenge that started today and has
    one successful scan logged on day 1 should return streak = 1; not
    0 (we did meet the threshold) and not 2 (we don't get to count
    the future).
    """

    percents, start_date = _build_percents(pattern="G")

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 1, (
        f"Expected streak=1 for a single good day on today; got {streak}."
    )


def test_all_skipped_days_returns_zero() -> None:
    """No effective days in a multi-day window → streak = 0.

    The walk visits every day, every one is skipped, the gap counter
    breaks the chain on day 2 — but no good day was ever anchored, so
    the committed streak is 0 (not the partial walk count).
    """

    # 7-day window, all skipped.
    start_date = _ANCHOR_TODAY - timedelta(days=6)

    streak = _current_streak(
        day_percents={},
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 0, (
        f"Expected streak=0 for a 7-day all-skipped window; got {streak}."
    )


def test_below_threshold_day_does_not_anchor() -> None:
    """A day with percent below the 70 threshold is NOT a good day.

    Treat the below-threshold day exactly like a skipped day for
    streak purposes — it bumps the gap counter without anchoring.
    Two consecutive below-threshold days break the chain.
    """

    # Pattern: B B G  (today=G, but the two days before are below threshold)
    # walk: day 0 G (anchor at offset 0) → streak so far = 1
    #       day -1 B (gap=1, no break)
    #       day -2 B (gap=2 → break)
    # final streak = 1 (only today's G anchored)
    percents, start_date = _build_percents(pattern="B B G")

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 1, (
        f"Expected streak=1 for 'B B G' (two below-threshold days "
        f"before today break the chain); got {streak}."
    )


def test_below_threshold_at_exactly_threshold_minus_one_is_not_good() -> None:
    """Edge case at the threshold boundary: 69 is not good, 70 is.

    Pins the exact comparison: ``percent >= STREAK_THRESHOLD_PERCENT``
    — strictly less than the threshold is non-good. Without this
    test, a future change from ``>=`` to ``>`` would silently lose
    days at the boundary.
    """

    just_below = STREAK_THRESHOLD_PERCENT - 1  # 69
    at_threshold = STREAK_THRESHOLD_PERCENT     # 70

    # Day -1 is at exactly the threshold (good); day 0 is just below
    # (not good, bumps gap to 1). We have one good day at offset 1 —
    # but the gap on offset 0 is the FIRST entry in the walk, so by
    # the time we get to the good day at offset 1, gap_run is already
    # 1. Since we don't break (gap_run < 2), we anchor at offset 1
    # and streak = 2.
    yesterday = _ANCHOR_TODAY - timedelta(days=1)
    percents = {_ANCHOR_TODAY: just_below, yesterday: at_threshold}
    start_date = yesterday

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 2, (
        f"Expected streak=2 (one forgiven below-threshold today, one "
        f"good yesterday at exactly the threshold); got {streak}. "
        "Boundary comparison must be `>=`."
    )


def test_terminal_status_completed_returns_zero() -> None:
    """Challenge with status='completed' → streak = 0 regardless of history.

    Locked by ``habit-rules-final`` §"Streak rule": terminal statuses
    freeze the current streak to 0. Even a perfect 30-day chain of
    good days returns 0 here. ``best_streak_ever`` is the metric that
    surfaces those historical highs (computed by a separate helper).
    """

    # 30 good days, status=completed → must return 0.
    percents, start_date = _build_percents(pattern="G" * 30)

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="completed",
    )

    assert streak == 0, (
        f"Expected streak=0 for status='completed' with 30 good days; "
        f"got {streak}. Terminal-status freeze is broken."
    )


def test_terminal_status_abandoned_returns_zero() -> None:
    """Challenge with status='abandoned' → streak = 0.

    Same rule as ``completed``: terminal statuses surface as zero
    current streak. Tests both legs of the freeze so a future regex
    that catches only ``completed`` doesn't slip past code review.
    """

    percents, start_date = _build_percents(pattern="G G G G G")

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="abandoned",
    )

    assert streak == 0, (
        f"Expected streak=0 for status='abandoned'; got {streak}. "
        "Both terminal statuses must freeze."
    )


def test_walk_stops_at_start_date() -> None:
    """Days BEFORE the challenge's ``start_date`` are not walked.

    The helper must NOT reach into pre-challenge history (a different
    challenge's days, or pre-existing scan rows in dev data) — the
    walk is bounded by ``start_date``. Without this guard, two
    challenges that share a date range would contaminate each other's
    streaks.
    """

    # 3-day window inside a longer "history" dataset. The map carries
    # good days BEFORE start_date that the walk must ignore.
    start_date = _ANCHOR_TODAY - timedelta(days=2)
    percents = {
        # Inside the window: today, yesterday, day-before — all good.
        _ANCHOR_TODAY: 100,
        _ANCHOR_TODAY - timedelta(days=1): 100,
        _ANCHOR_TODAY - timedelta(days=2): 100,
        # Outside (older than start_date): also good. These MUST NOT
        # extend the streak because they belong to a different
        # challenge / pre-history.
        _ANCHOR_TODAY - timedelta(days=3): 100,
        _ANCHOR_TODAY - timedelta(days=4): 100,
    }

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == 3, (
        f"Expected streak=3 (only the 3-day window's good days count); "
        f"got {streak}. Walk bound at start_date is broken."
    )


def test_start_date_after_today_returns_zero() -> None:
    """Defensive: a challenge whose start_date is in the future → 0.

    A malformed input (start_date > today) has no active days yet.
    The helper must short-circuit to 0 instead of looping into
    negative offsets or returning a bogus streak.
    """

    future_start = _ANCHOR_TODAY + timedelta(days=5)

    streak = _current_streak(
        day_percents={},
        today=_ANCHOR_TODAY,
        start_date=future_start,
        status="active",
    )

    assert streak == 0, (
        f"Expected streak=0 for start_date > today; got {streak}."
    )


@pytest.mark.parametrize(
    "pattern, expected",
    [
        # Single good day is the minimum viable streak.
        ("G", 1),
        # Two good days = streak 2.
        ("G G", 2),
        # Long streak with no gaps.
        ("G G G G G G G G G G", 10),
        # One gap at the very start (oldest day) — gap doesn't extend
        # the streak past the most-recent good-day anchor. Walk:
        # today=G(anchor 0), -1=G(anchor 1), -2=G(anchor 2),
        # -3=G(anchor 3), -4=_(gap=1, no break). End of window.
        # Streak = last_good+1 = 4. The lone gap at the OLDEST day
        # is not a break but also not a span-extender — the chain
        # ends at the last good-day anchor (today-3).
        ("_ G G G G", 4),
        # One gap on today (rightmost) — forgiven, no break yet.
        # Walk: today=_ (gap=1), -1=G (anchor at offset 1), -2=G, -3=G, -4=G
        # Streak = last_good_offset + 1 = 1 + 1 + 3 = 5? Let's trace:
        # offset 0: today missing, gap_run=1, last_good=None
        # offset 1: G, gap_run=0, last_good=1
        # offset 2: G, gap_run=0, last_good=2
        # offset 3: G, gap_run=0, last_good=3
        # offset 4: G, gap_run=0, last_good=4
        # End of window. Return last_good+1 = 5.
        ("G G G G _", 5),
        # All non-good (B = below threshold) → 0.
        ("B B B B B", 0),
        # Mixed B and G: B B G → break at offset 2 before anchoring at
        # offset 0 (the only G). Wait — pattern reads oldest→newest, so
        # rightmost is today: B B G means B=oldest, B=middle, G=today.
        # Walk back: today=G (anchor offset 0), -1=B (gap=1), -2=B
        # (gap=2 → break). Streak = 1.
        ("B B G", 1),
    ],
)
def test_streak_table(pattern: str, expected: int) -> None:
    """Parametric sweep covering common streak shapes.

    Each row pins one observable property of the algorithm. Together
    they form a regression net — a single failing row points at a
    specific edge of the rule that drifted.
    """

    percents, start_date = _build_percents(pattern=pattern)

    streak = _current_streak(
        day_percents=percents,
        today=_ANCHOR_TODAY,
        start_date=start_date,
        status="active",
    )

    assert streak == expected, (
        f"pattern={pattern!r} expected streak={expected}, got {streak}"
    )


# ---------------------------------------------------------------------------
# 4.2 — Backdated repair
# ---------------------------------------------------------------------------


def test_backdated_scan_repairs_streak() -> None:
    """A retroactively-uploaded scan for a missed day fixes the streak.

    Scenario:

    1. The user has a 5-day window. Day -2 was missed at the time —
       no scan uploaded. The chain at first looked like::

           G G _ _ G   →   today=G (offset 0), -1=_ (gap=1), -2=_
           (gap=2 → BREAK at offset 2). last_good=offset 0. Streak = 1.

    2. The user uploads a scan for day -2 retroactively. The
       aggregation re-runs on the next ``GET /api/v1/landing`` and
       the ``day_percents`` map now includes day -2 with a good
       percent. The shape becomes::

           G G _ G G   →   today=G, -1=_, -2=G, -3=G, -4=G
           Walk: offset 0=G (anchor 0), offset 1=_ (gap=1), offset 2=G
           (anchor 2, gap reset), offset 3=G (anchor 3), offset 4=G
           (anchor 4). End of window. Streak = 4 + 1 = 5.

    The repair is observable as a transition from ``1`` to ``5``
    between two calls with different inputs. The helper has no
    "repair" branch — it just re-computes from the current map, so
    the behavior is the natural consequence of the algorithm. This
    test is the regression guard for that contract: backdated
    activity MUST surface on the next pass.
    """

    today = _ANCHOR_TODAY
    start_date = today - timedelta(days=4)
    yesterday = today - timedelta(days=1)
    two_days_ago = today - timedelta(days=2)
    three_days_ago = today - timedelta(days=3)
    four_days_ago = today - timedelta(days=4)

    # Pre-repair: day -2 missing, day -1 missing.
    pre_repair: DayPercents = {
        today: 100,
        # day -1 missing
        # day -2 missing
        three_days_ago: 100,
        four_days_ago: 100,
    }

    pre_streak = _current_streak(
        day_percents=pre_repair,
        today=today,
        start_date=start_date,
        status="active",
    )
    # Walk pre-repair: offset 0=G(anchor 0), offset 1=_(gap=1),
    # offset 2=_(gap=2 → break). Final = last_good+1 = 1.
    assert pre_streak == 1, (
        f"Pre-repair sanity check: expected streak=1; got {pre_streak}. "
        "If this assertion fails, the test setup is wrong, not the "
        "repair logic."
    )

    # Post-repair: backdated scan uploaded for day -2, percent=100.
    # day -1 stays missing (it's a real skipped day).
    post_repair: DayPercents = {
        today: 100,
        # day -1 still missing
        two_days_ago: 100,  # ← the repair
        three_days_ago: 100,
        four_days_ago: 100,
    }

    post_streak = _current_streak(
        day_percents=post_repair,
        today=today,
        start_date=start_date,
        status="active",
    )
    # Walk post-repair: offset 0=G(anchor 0), offset 1=_(gap=1),
    # offset 2=G(anchor 2, gap reset), offset 3=G(anchor 3),
    # offset 4=G(anchor 4). End of window. Final = 4 + 1 = 5.
    assert post_streak == 5, (
        f"Post-repair: expected streak=5 (the backdated scan extends "
        f"the chain through the forgiven gap); got {post_streak}. "
        "Backdate repair is broken — the helper is not re-walking the "
        "freshly-supplied day_percents."
    )

    # And the repair is observable as a positive delta.
    assert post_streak > pre_streak, (
        f"Backdated scan must INCREASE the streak (pre={pre_streak}, "
        f"post={post_streak}); got a non-positive delta."
    )


def test_backdated_scan_below_threshold_does_not_repair() -> None:
    """A backdated scan below the threshold does NOT repair the streak.

    The repair path is governed by the same ``percent >= 70`` rule
    every other day uses — backdating a scan with a low percent
    leaves the gap effectively in place (it's an effective day, but
    not a good day; the gap counter still bumps).

    Scenario: same pre-repair state as the previous test, but the
    user uploads a scan with percent=50 for day -2. The chain shape
    remains::

        G _ B _ G   (today=G, -1=_, -2=B, -3=_, -4=G — wait, the
        original setup had day -3 and -4 as G. Let's re-do with a
        cleaner setup.)

    Actually use a simpler shape: Pre-repair = ``G _ _ G`` (4 days,
    4 good and gap). Backdate scan for day -2 with percent=30.
    The map gets the entry but the day still isn't good.
    Post-repair walk should still break the same way:
    today=G(anchor 0), -1=_(gap=1), -2=B(gap=2 → break).
    Streak = 1, identical to pre-repair.
    """

    today = _ANCHOR_TODAY
    start_date = today - timedelta(days=3)
    three_days_ago = today - timedelta(days=3)

    pre_repair: DayPercents = {
        today: 100,
        # day -1 missing
        # day -2 missing
        three_days_ago: 100,
    }

    pre_streak = _current_streak(
        day_percents=pre_repair,
        today=today,
        start_date=start_date,
        status="active",
    )
    assert pre_streak == 1, (
        f"Pre-repair sanity: expected streak=1; got {pre_streak}."
    )

    # Backdate scan for day -2 with percent=30 (below threshold).
    two_days_ago = today - timedelta(days=2)
    post_repair: DayPercents = {
        today: 100,
        two_days_ago: 30,  # ← below-threshold "repair" — not actually a fix
        three_days_ago: 100,
    }

    post_streak = _current_streak(
        day_percents=post_repair,
        today=today,
        start_date=start_date,
        status="active",
    )
    # Walk: offset 0=G(anchor 0), offset 1=_(gap=1), offset 2=B(gap=2
    # → break). Streak = 1, unchanged.
    assert post_streak == 1, (
        f"A below-threshold backdated scan must NOT repair the streak; "
        f"expected 1, got {post_streak}. The threshold check on the "
        "repaired day is missing."
    )
