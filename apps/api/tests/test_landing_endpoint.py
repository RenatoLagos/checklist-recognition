"""End-to-end tests for the M10 ``GET /api/v1/landing`` endpoint.

Covers the full wire surface: authentication via the seeded user,
the eager-loaded query path, the aggregation service, and the
:class:`LandingResponse` envelope. These tests need a real DB
because the path under test hinges on the ORM relationship loaders
(``selectinload`` chain) — replacing those with mocks would defeat
the regression value.

Three test categories live here:

* **Happy path with multiple challenges** — the
  ``test_landing_with_three_challenges_returns_correct_payload``
  test seeds a user with one of each challenge status (active /
  completed / abandoned), some scans across them, and asserts the
  response shape, the per-challenge counts, and the ordering.

* **Edge cases** — empty user (zero challenges), active challenge
  with zero scans, future-dated scan clipping, and the heatmap-
  window boundary behavior.

* **Cross-user guardrail** — a challenge owned by a different user
  must not appear in the seeded user's payload (the user-scoping
  in ``_build_user_query`` enforces this; the test pins it).

Per-test isolation rides on the savepoint pattern in
``conftest.py``: every row inserted through the factory fixtures
or the API is rolled back when the test ends.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.scan import Scan
from daymark_api.models.user import User


# A fixed anchor so the seed dates are deterministic across runs.
# The real endpoint uses ``date.today()`` in production; the integration
# tests pin this anchor by computing relative dates from
# ``date.today()`` at test time, so the assertions are stable
# regardless of when the suite runs.
def _today() -> date:
    """Return the same anchor the production service uses (UTC server time)."""

    return date.today()


# ---------------------------------------------------------------------------
# Helpers — seed an end-to-end (template, items, challenge, page, scan,
# item_results) graph through the fixture factories.
# ---------------------------------------------------------------------------


async def _seed_full_day(
    *,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_page_instance: Any,
    make_item_result: Any,
    user: User,
    challenge: Any,
    iso_date: date,
    challenge_day: int,
    template: Any | None = None,
    items_total: int = 5,
    items_checked: int = 5,
    add_scan: bool = True,
) -> dict[str, Any]:
    """Seed one (template, items, page, scan, item_results) day for a challenge.

    ``items_total`` and ``items_checked`` control the per-day
    percent: a fully-checked 5/5 day is 100% (good), a 3/5 day is
    60% (effective but below threshold), and so on.

    ``add_scan=False`` skips the Scan row entirely so the helpers
    treat the day as skipped (no effective day).

    Returns the dict of created objects so the caller can assert
    against IDs.
    """

    if template is None:
        template = await make_template(user, name=f"tpl_{iso_date.isoformat()}")
    items = [
        await make_template_item(template, label=f"item_{i}", position_index=i)
        for i in range(items_total)
    ]
    page = await make_page_instance(
        template=template,
        challenge=challenge,
        challenge_day=challenge_day,
        iso_date=iso_date,
        display_date=iso_date.isoformat(),
    )
    if add_scan:
        scan = Scan(
            page_instance_id=page.id,
            uploaded_by_user_id=user.id,
            image_path=f"/tmp/{page.id}.jpg",
            processing_status="completed",
        )
        db_session.add(scan)
        await db_session.flush()
    else:
        scan = None

    item_results = []
    for idx, item in enumerate(items):
        ir = await make_item_result(
            page=page,
            item=item,
            value=idx < items_checked,
            scan_id=scan.id if scan else None,
        )
        item_results.append(ir)

    return {
        "template": template,
        "items": items,
        "page": page,
        "scan": scan,
        "item_results": item_results,
    }


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_landing_endpoint_returns_full_payload_shape(
    client: AsyncClient,
) -> None:
    """``GET /api/v1/landing`` returns the four-part envelope.

    Smoke test: even with a fresh user (zero challenges), the
    handler returns 200 with profile + global_stats + empty
    challenges + empty heatmap.
    """

    response = await client.get("/api/v1/landing")

    assert response.status_code == 200, response.text
    body = response.json()

    # Top-level keys pinned by LandingResponse.
    assert set(body.keys()) == {"profile", "global_stats", "challenges", "heatmap"}

    profile = body["profile"]
    assert set(profile.keys()) == {"display_name", "avatar_url", "bio"}

    stats = body["global_stats"]
    assert set(stats.keys()) == {
        "total_challenges",
        "completed_count",
        "in_progress_count",
        "best_streak_ever",
    }

    # Empty user — every count zero, both lists empty.
    assert stats["total_challenges"] == 0
    assert stats["completed_count"] == 0
    assert stats["in_progress_count"] == 0
    assert stats["best_streak_ever"] == 0
    assert body["challenges"] == []
    assert body["heatmap"] == []


@pytest.mark.asyncio
async def test_landing_endpoint_does_not_leak_user_id(
    client: AsyncClient,
) -> None:
    """The landing payload MUST NOT carry ``user_id`` at any depth.

    Pins the project-wide rule (see test_openapi_smoke.py and
    test_user_scoping_guardrail.py): user_id is auth-derived and
    never appears on the wire.
    """

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            assert "user_id" not in node, f"user_id leaked at {node!r}"
            for value in node.values():
                _walk(value)
        elif isinstance(node, list):
            for entry in node:
                _walk(entry)

    _walk(response.json())


# ---------------------------------------------------------------------------
# Multiple-challenges scenario (Phase 4.3 acceptance)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_landing_with_three_challenges_returns_ordered_cards(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """Seeded user with 3 challenges (active/completed/abandoned) gets ordered cards.

    Locked ordering rule (from spec/design):

    1. ``active`` — by current_streak desc, ties by start_date desc.
    2. ``completed`` — by end_date desc.
    3. ``abandoned`` — by end_date desc.

    The integration test seeds three challenges with controlled scan
    history and asserts:
    - response shape matches LandingResponse;
    - global_stats counts are correct;
    - challenges list is ordered per the rule;
    - heatmap reflects the seeded scans.
    """

    today = _today()

    # Look up the seeded user (the API auth resolves it via email).
    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    # Active challenge — 3 good days in a row leading up to today.
    active_ch = await make_challenge(
        seeded_user,
        name="active-3day",
        total_days=30,
        start_date=today - timedelta(days=2),
        status="active",
    )
    active_template = await make_template(seeded_user, name="active-tpl")
    for day_offset in range(3):
        await _seed_full_day(
            db_session=db_session,
            make_template=make_template,
            make_template_item=make_template_item,
            make_page_instance=make_page_instance,
            make_item_result=make_item_result,
            user=seeded_user,
            challenge=active_ch,
            iso_date=today - timedelta(days=2 - day_offset),
            challenge_day=day_offset + 1,
            template=active_template,
            items_total=5,
            items_checked=5,
        )

    # Completed challenge — finished a few days ago.
    completed_ch = await make_challenge(
        seeded_user,
        name="completed-old",
        total_days=10,
        start_date=today - timedelta(days=15),
        end_date=today - timedelta(days=6),
        status="completed",
    )
    # Add one good day so best_streak_ever picks it up.
    completed_template = await make_template(seeded_user, name="completed-tpl")
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=completed_ch,
        iso_date=today - timedelta(days=10),
        challenge_day=6,
        template=completed_template,
        items_total=4,
        items_checked=4,
    )

    # Abandoned challenge — abandoned three weeks ago, but had a long streak.
    abandoned_ch = await make_challenge(
        seeded_user,
        name="abandoned-with-history",
        total_days=30,
        start_date=today - timedelta(days=30),
        end_date=today - timedelta(days=21),
        status="abandoned",
    )
    abandoned_template = await make_template(seeded_user, name="abandoned-tpl")
    # Seed a 7-day perfect chain inside the abandoned window. This
    # historical chain MUST contribute to best_streak_ever.
    for day_offset in range(7):
        await _seed_full_day(
            db_session=db_session,
            make_template=make_template,
            make_template_item=make_template_item,
            make_page_instance=make_page_instance,
            make_item_result=make_item_result,
            user=seeded_user,
            challenge=abandoned_ch,
            iso_date=today - timedelta(days=29 - day_offset),
            challenge_day=day_offset + 1,
            template=abandoned_template,
            items_total=10,
            items_checked=10,
        )

    await db_session.flush()

    # ---- Hit the endpoint. -----------------------------------------------
    response = await client.get("/api/v1/landing")
    assert response.status_code == 200, response.text
    body = response.json()

    # ---- Global stats. ---------------------------------------------------
    stats = body["global_stats"]
    assert stats["total_challenges"] == 3
    assert stats["completed_count"] == 1
    assert stats["in_progress_count"] == 1
    # The abandoned challenge had a 7-day perfect chain — that wins.
    assert stats["best_streak_ever"] == 7, (
        f"Expected best_streak_ever=7 (the abandoned 7-day chain MUST "
        f"contribute per habit-rules-final); got {stats['best_streak_ever']}"
    )

    # ---- Challenges list ordering. ---------------------------------------
    cards = body["challenges"]
    assert len(cards) == 3
    statuses = [c["status"] for c in cards]
    assert statuses == ["active", "completed", "abandoned"], (
        f"Expected ordering [active, completed, abandoned]; got {statuses}"
    )

    # The active card has a 3-day streak.
    active_card = cards[0]
    assert active_card["name"] == "active-3day"
    assert active_card["current_streak"] == 3
    # 3 good days / 3 elapsed days = 100% (per habit-rules-final formula).
    assert active_card["progress_percent"] == 100
    # Active challenge with three perfect days has no forgiven gaps —
    # the rest-day chip stays empty until a slip happens. Pins the
    # post-M10 follow-up wire shape (see engram topic
    # ``sdd/followups/landing-rest-day-chip``).
    assert active_card["recent_rest_days"] == []

    # Terminal challenges always serialize current_streak=0.
    completed_card = cards[1]
    assert completed_card["name"] == "completed-old"
    assert completed_card["current_streak"] == 0
    # Terminal statuses ALWAYS serialize an empty rest-day list — the
    # FE never shows the chip for completed / abandoned challenges.
    assert completed_card["recent_rest_days"] == []

    abandoned_card = cards[2]
    assert abandoned_card["name"] == "abandoned-with-history"
    assert abandoned_card["current_streak"] == 0
    assert abandoned_card["recent_rest_days"] == []

    # ---- Heatmap reflects the seeded scans. ------------------------------
    heatmap = body["heatmap"]
    # Active 3 days + completed 1 day + abandoned 7 days = 11 distinct
    # scan days, all inside the default 365-day window.
    assert len(heatmap) == 11
    # Sorted ascending.
    dates_iso = [c["date"] for c in heatmap]
    assert dates_iso == sorted(dates_iso)


# ---------------------------------------------------------------------------
# Edge cases (Phase 4.4 acceptance)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_landing_empty_user_returns_zero_stats_and_empty_arrays(
    client: AsyncClient,
) -> None:
    """User with zero challenges → arrays empty, every count zero, profile present."""

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()

    assert body["profile"]["display_name"]  # non-empty (seeded)
    assert body["global_stats"] == {
        "total_challenges": 0,
        "completed_count": 0,
        "in_progress_count": 0,
        "best_streak_ever": 0,
    }
    assert body["challenges"] == []
    assert body["heatmap"] == []


@pytest.mark.asyncio
async def test_landing_active_challenge_with_zero_scans(
    client: AsyncClient,
    db_session: AsyncSession,
    make_challenge: Any,
) -> None:
    """Active challenge with no scans → progress=0, streak=0, no heatmap data.

    Locks the "fresh challenge" presentation: the user just created
    a challenge and hasn't scanned anything yet. Progress must NOT
    show 100% (an empty challenge isn't done).
    """

    today = _today()

    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    await make_challenge(
        seeded_user,
        name="empty-challenge",
        total_days=30,
        start_date=today,
        status="active",
    )
    await db_session.flush()

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()

    assert body["global_stats"]["in_progress_count"] == 1
    assert body["global_stats"]["best_streak_ever"] == 0

    cards = body["challenges"]
    assert len(cards) == 1
    card = cards[0]
    assert card["name"] == "empty-challenge"
    assert card["current_streak"] == 0
    assert card["progress_percent"] == 0
    # No scans → no heatmap cells.
    assert body["heatmap"] == []


@pytest.mark.asyncio
async def test_landing_future_dated_scan_is_clipped(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """A page with iso_date > today is clipped — no streak credit, no heatmap cell.

    Defensive against a buggy seed or a manually-rendered future
    page leaking into the calculation. UTC server time is the
    authority.
    """

    today = _today()

    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    challenge = await make_challenge(
        seeded_user,
        name="time-traveler",
        total_days=30,
        start_date=today,
        status="active",
    )

    # Today: a real good day.
    template = await make_template(seeded_user, name="tt-tpl")
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today,
        challenge_day=1,
        template=template,
        items_total=5,
        items_checked=5,
    )

    # Tomorrow: a forbidden future-dated good day. Must be clipped.
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today + timedelta(days=1),
        challenge_day=2,
        template=template,
        items_total=5,
        items_checked=5,
    )
    await db_session.flush()

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()

    cards = body["challenges"]
    assert len(cards) == 1
    # Streak = 1 (today only). The future-dated day is silently
    # dropped, NOT counted as a 2-day streak.
    assert cards[0]["current_streak"] == 1, (
        f"Future-dated scan polluted the streak; expected 1, got "
        f"{cards[0]['current_streak']}"
    )

    # Heatmap has only today (one day), not today + tomorrow.
    heatmap_dates = [c["date"] for c in body["heatmap"]]
    assert heatmap_dates == [today.isoformat()]


@pytest.mark.asyncio
async def test_landing_heatmap_window_clamps_old_days(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """A scan older than ``window_days`` is excluded from the heatmap.

    Pins the design's window contract: when the caller passes a
    smaller window, days outside it are dropped from the heatmap
    (but they STILL contribute to the per-challenge cards because
    challenge metrics are window-independent).
    """

    today = _today()

    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    challenge = await make_challenge(
        seeded_user,
        name="window-test",
        total_days=60,
        start_date=today - timedelta(days=20),
        status="active",
    )

    template = await make_template(seeded_user, name="window-tpl")
    # Day -15 (outside a 7-day window).
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today - timedelta(days=15),
        challenge_day=6,
        template=template,
        items_total=5,
        items_checked=5,
    )
    # Today (inside any reasonable window).
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today,
        challenge_day=21,
        template=template,
        items_total=5,
        items_checked=5,
    )
    await db_session.flush()

    # Default window — both days present.
    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()
    heatmap_dates = sorted(c["date"] for c in body["heatmap"])
    assert len(heatmap_dates) == 2

    # Tight 7-day window — only today survives.
    response = await client.get("/api/v1/landing?window_days=7")
    assert response.status_code == 200
    body = response.json()
    heatmap_dates = [c["date"] for c in body["heatmap"]]
    assert heatmap_dates == [today.isoformat()]


@pytest.mark.asyncio
async def test_landing_heatmap_window_below_minimum_returns_422(
    client: AsyncClient,
) -> None:
    """``window_days < 7`` is rejected at the FastAPI parameter layer (422)."""

    response = await client.get("/api/v1/landing?window_days=3")
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_landing_heatmap_window_above_maximum_returns_422(
    client: AsyncClient,
) -> None:
    """``window_days > 730`` is rejected (clamped to the design's [7, 730])."""

    response = await client.get("/api/v1/landing?window_days=10000")
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_landing_omits_days_with_no_scan_in_heatmap(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """Days with no page (or page without scan) are NOT emitted as 0% cells.

    The FE renders the gap as the empty / grey "no data" state. The
    API contract is that the heatmap only carries effective days.
    """

    today = _today()

    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    challenge = await make_challenge(
        seeded_user,
        name="gap-test",
        total_days=30,
        start_date=today - timedelta(days=4),
        status="active",
    )

    template = await make_template(seeded_user, name="gap-tpl")
    # Day -4: scan exists.
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today - timedelta(days=4),
        challenge_day=1,
        template=template,
        items_total=5,
        items_checked=5,
    )
    # Day -2: page exists but NO SCAN — must be omitted.
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today - timedelta(days=2),
        challenge_day=3,
        template=template,
        items_total=5,
        items_checked=2,
        add_scan=False,  # ← key: skipped day, no Scan row
    )
    # Today: scan exists.
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=seeded_user,
        challenge=challenge,
        iso_date=today,
        challenge_day=5,
        template=template,
        items_total=5,
        items_checked=5,
    )
    await db_session.flush()

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()

    heatmap_dates = sorted(c["date"] for c in body["heatmap"])
    expected = sorted(
        [
            (today - timedelta(days=4)).isoformat(),
            today.isoformat(),
        ],
    )
    assert heatmap_dates == expected, (
        f"Expected only effective days in heatmap (no scan == no cell); "
        f"got {heatmap_dates}"
    )


# ---------------------------------------------------------------------------
# Cross-user guardrail
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_landing_active_challenge_with_forgiven_gap_surfaces_rest_day(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """An active challenge with a forgiven slip surfaces the rest-day date.

    Post-M10 follow-up: ``ChallengeCardOut.recent_rest_days``
    surfaces the dates of skipped / below-threshold days the
    two-day rule forgave inside the active streak window.

    Scenario: 5-day active challenge with a single skipped day at
    offset 2 from today. Pattern (oldest→newest): ``G G _ G G``.
    The single ``_`` is forgiven by the two-day rule; the streak
    spans all 5 calendar days, and the forgiven day's date appears
    in ``recent_rest_days``.

    Pins:
    - The field is populated for active challenges.
    - The date is the ISO-8601 string of the forgiven day.
    - Wire serialization round-trips through Pydantic correctly.
    """

    today = _today()

    from sqlalchemy import select

    from daymark_api.core.config import get_settings

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    challenge = await make_challenge(
        seeded_user,
        name="rest-day-scenario",
        total_days=30,
        start_date=today - timedelta(days=4),
        status="active",
    )
    template = await make_template(seeded_user, name="rest-day-tpl")

    # Pattern G G _ G G (today=G, offset 2 = forgiven gap).
    # Seed days at offsets 0, 1, 3, 4 (skip offset 2).
    for offset in (4, 3, 1, 0):
        await _seed_full_day(
            db_session=db_session,
            make_template=make_template,
            make_template_item=make_template_item,
            make_page_instance=make_page_instance,
            make_item_result=make_item_result,
            user=seeded_user,
            challenge=challenge,
            iso_date=today - timedelta(days=offset),
            challenge_day=5 - offset,
            template=template,
            items_total=5,
            items_checked=5,  # 100% — well above the 70 threshold
        )
    await db_session.flush()

    response = await client.get("/api/v1/landing")
    assert response.status_code == 200, response.text
    body = response.json()

    cards = body["challenges"]
    assert len(cards) == 1
    card = cards[0]

    # Streak spans all 5 calendar days (the gap is forgiven).
    assert card["current_streak"] == 5, (
        f"Streak should span the forgiven gap; expected 5, got "
        f"{card['current_streak']}."
    )

    # Rest-day list contains exactly the offset-2 date.
    expected_rest_day = (today - timedelta(days=2)).isoformat()
    assert card["recent_rest_days"] == [expected_rest_day], (
        f"Expected recent_rest_days=[{expected_rest_day}] (the one "
        f"forgiven gap); got {card['recent_rest_days']}."
    )


@pytest.mark.asyncio
async def test_landing_does_not_surface_other_users_challenges(
    client: AsyncClient,
    db_session: AsyncSession,
    other_user: User,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """Challenges owned by a different user MUST NOT appear in the response.

    Pins the user-scoping in ``_build_user_query`` against any
    refactor that would accidentally drop the WHERE clause.
    """

    today = _today()

    other_challenge = await make_challenge(
        other_user,
        name="not-yours",
        total_days=30,
        start_date=today - timedelta(days=3),
        status="active",
    )
    other_template = await make_template(other_user, name="other-tpl")
    await _seed_full_day(
        db_session=db_session,
        make_template=make_template,
        make_template_item=make_template_item,
        make_page_instance=make_page_instance,
        make_item_result=make_item_result,
        user=other_user,
        challenge=other_challenge,
        iso_date=today,
        challenge_day=4,
        template=other_template,
        items_total=5,
        items_checked=5,
    )
    await db_session.flush()

    # Hit the endpoint as the seeded user (not other_user).
    response = await client.get("/api/v1/landing")
    assert response.status_code == 200
    body = response.json()

    assert body["global_stats"]["total_challenges"] == 0
    assert body["challenges"] == []
    assert body["heatmap"] == []


# ---------------------------------------------------------------------------
# Aggregation self-correction with the per-item weekdays_mask filter.
# ---------------------------------------------------------------------------
#
# The render endpoint filters items by weekday before rendering, so the
# child ``item_results`` rows that the upsert path creates only cover
# the items that were actually printed on the page. The landing
# aggregation reads ``len(page.item_results)`` as the per-day total, so
# dropping items at render time naturally drops them from the
# denominator — no bookkeeping needed in services/landing.py.
#
# This test pins that contract: a mixed-weekday template still
# produces a clean 100% on a day where only one item is in scope, even
# though the parent template has multiple items with different masks.


@pytest.mark.asyncio
async def test_aggregation_self_corrects_with_weekday_filter(
    client: AsyncClient,
    db_session: AsyncSession,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
    make_item_result: Any,
) -> None:
    """Per-day percent uses the FILTERED denominator, not the full template.

    Seed: a challenge with two items on its template — one item whose
    mask matches today's weekday and one item whose mask matches a
    different weekday. The page lands on today, so only the matching
    item's ``item_result`` row would have been created by the
    render → upsert flow. The user marks the single visible item as
    checked.

    Expected: per-day percent = 100% (1 checked / 1 total). A naive
    aggregator that read ``len(template.items)`` instead of
    ``len(page.item_results)`` would show 50% (1 checked / 2 total),
    which is the bug we're guarding against — that bug would also
    drag the day below the 70% streak threshold and silently break
    the "good day" classification.

    Anchored to ``date.today()`` (UTC server time) so the challenge's
    ``elapsed_days_count`` is exactly 1 — keeps the math trivially
    100% regardless of when the suite runs.
    """

    from sqlalchemy import select, text as _sql_text

    from daymark_api.core.config import get_settings
    from daymark_api.models.scan import Scan

    settings = get_settings()
    seeded_user = (
        await db_session.execute(
            select(User).where(User.email == settings.daymark_user_email),
        )
    ).scalar_one()

    today = _today()
    today_weekday = today.weekday()
    # Pick "the day after today" as the off-day so the off-day mask
    # cannot accidentally include today's weekday bit. Also handles
    # the wrap-around at Sunday (weekday=6 → next is Monday=0).
    off_weekday = (today_weekday + 1) % 7

    # Active challenge anchored on today — elapsed_days_count = 1, so
    # the per-day good-day count divides cleanly into 100%.
    challenge = await make_challenge(
        seeded_user,
        name="weekday-filter-active",
        total_days=30,
        start_date=today,
        status="active",
    )
    template = await make_template(seeded_user, name="weekday-filter-tpl")
    item_today = await make_template_item(
        template, label="today-only", position_index=0
    )
    item_off = await make_template_item(
        template, label="off-day-only", position_index=1
    )
    # Set the per-item masks via raw SQL (the wire-level PATCH path
    # is exercised in test_template_items_crud.py; this test focuses
    # on the aggregation invariant).
    await db_session.execute(
        _sql_text(
            "UPDATE template_items SET weekdays_mask = :m WHERE id = :i"
        ),
        {"m": 1 << today_weekday, "i": item_today.id},
    )
    await db_session.execute(
        _sql_text(
            "UPDATE template_items SET weekdays_mask = :m WHERE id = :i"
        ),
        {"m": 1 << off_weekday, "i": item_off.id},
    )

    page = await make_page_instance(
        template=template,
        challenge=challenge,
        challenge_day=1,
        iso_date=today,
        display_date=today.isoformat(),
    )

    # Simulate the render -> upsert flow: only the today-only item is
    # on the page, so only its item_result row exists. (The render
    # endpoint itself is exercised in test_pages_render.py; here we
    # reproduce the post-render state directly because the landing
    # aggregation only depends on what's in page.item_results.)
    scan = Scan(
        page_instance_id=page.id,
        uploaded_by_user_id=seeded_user.id,
        image_path=f"/tmp/{page.id}.jpg",
        processing_status="completed",
    )
    db_session.add(scan)
    await db_session.flush()

    await make_item_result(
        page=page,
        item=item_today,
        value=True,
        scan_id=scan.id,
    )
    # NOTE: no item_result for item_off — it wasn't on the printed
    # page, so the upsert flow never created a row for it. This is
    # the exact state the render filter produces in production.

    await db_session.flush()

    # Hit the landing endpoint and assert the active card.
    response = await client.get("/api/v1/landing")
    assert response.status_code == 200, response.text
    body = response.json()

    cards = body["challenges"]
    assert len(cards) == 1
    card = cards[0]
    assert card["name"] == "weekday-filter-active"
    # 1 good day / 1 elapsed day = 100%. If the aggregator computed
    # the per-day percent off ``len(template.items)`` (1 checked / 2
    # total = 50%) instead of ``len(page.item_results)``, the day
    # would fall below the 70% streak threshold → not a good day →
    # progress_percent = 0%. The 100% assertion is the canary.
    assert card["progress_percent"] == 100, (
        f"Expected progress_percent=100 (filter self-corrects the "
        f"denominator); got {card['progress_percent']}. The aggregator "
        f"must read len(page.item_results), not len(template.items)."
    )
    # And the per-day percent crosses the 70% threshold, so the day is
    # a good day → current_streak == 1.
    assert card["current_streak"] == 1, (
        f"Expected current_streak=1 (one good day with the filtered "
        f"denominator); got {card['current_streak']}."
    )

    # Heatmap path uses the same snapshot rule as _build_day_percents:
    # today's cell must be 100%, NOT 50%. Guards against the
    # _aggregate_day_counts denominator drifting back to
    # len(template.items) — that bug would render today's heatmap cell
    # as a 50% intensity (1 checked of 2 "items") instead of the true
    # 100% the user actually achieved.
    today_cells = [c for c in body["heatmap"] if c["date"] == today.isoformat()]
    assert len(today_cells) == 1, (
        f"Heatmap should have exactly one cell for today; got "
        f"{[c['date'] for c in body['heatmap']]}"
    )
    assert today_cells[0]["percent"] == 100, (
        f"Expected today's heatmap cell percent=100 (filter self-corrects "
        f"the denominator); got {today_cells[0]['percent']}. The heatmap "
        f"aggregator must read len(page.item_results), not "
        f"len(template.items) — same snapshot rule as _build_day_percents."
    )
