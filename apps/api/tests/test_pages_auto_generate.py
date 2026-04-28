"""Tests for the M11 bulk ``POST /challenges/{id}/pages/auto-generate``.

Covers the locked acceptance criteria:

* Empty challenge: with N <= total_days, generates exactly N pages
  starting from day 1, walking forward; iso_date is computed as
  ``start_date + (day - 1)``.
* Partial-existing challenge: the walker finds the first missing day
  and skips already-present days silently. Days are still strictly
  increasing in the returned ``first_created_day``/``last_created_day``.
* Cap at total_days: a count overflow is clipped on the server (no
  pages created past day == total_days). Re-running on a full challenge
  is a no-op (created_count == 0).
* Validation: count out of range (0, 121, missing) returns 422.
* Cross-user guardrail: another user's challenge_id returns 404.
* Idempotency: calling the endpoint twice with the same body never
  creates duplicates (the day uniqueness invariant + the in-walk skip
  check both enforce it).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient


# ---------------------------------------------------------------------------
# Helpers — match the rest of tests/test_pages_*.py.
# ---------------------------------------------------------------------------


async def _create_template(client: AsyncClient, name: str = "tpl") -> dict[str, Any]:
    response = await client.post(
        "/api/v1/templates",
        json={"name": name, "title": name.upper()},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(
    client: AsyncClient,
    *,
    name: str = "ch",
    total_days: int = 30,
    start_date: str = "2026-01-01",
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/challenges",
        json={
            "name": name,
            "total_days": total_days,
            "start_date": start_date,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_page(
    client: AsyncClient,
    challenge_id: str,
    template_id: str,
    *,
    challenge_day: int,
    iso_date: str,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/challenges/{challenge_id}/pages",
        json={
            "template_id": template_id,
            "challenge_day": challenge_day,
            "iso_date": iso_date,
            "display_date": iso_date,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Happy-path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auto_generate_empty_challenge_creates_n_pages(
    client: AsyncClient,
) -> None:
    """Bulk on an empty challenge with count=5 creates days 1..5."""

    # Single-template path → fallback resolution picks it.
    await _create_template(client)
    ch = await _create_challenge(client, total_days=30, start_date="2026-05-01")

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 5},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body == {
        "created_count": 5,
        "skipped_count": 0,
        "first_created_day": 1,
        "last_created_day": 5,
    }

    # The actual rows landed: iso_date = start_date + (day-1).
    listing = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    assert listing.status_code == 200
    pages = listing.json()
    assert [p["challenge_day"] for p in pages] == [1, 2, 3, 4, 5]
    assert [p["iso_date"] for p in pages] == [
        "2026-05-01",
        "2026-05-02",
        "2026-05-03",
        "2026-05-04",
        "2026-05-05",
    ]
    # display_date is set (NOT NULL invariant) and stable.
    for p in pages:
        assert p["display_date"] == p["iso_date"]


@pytest.mark.asyncio
async def test_auto_generate_skips_existing_days_silently(
    client: AsyncClient,
) -> None:
    """With days 1, 3, 5 already present, count=3 fills 2, 4, 6."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client, total_days=30, start_date="2026-01-01")

    # Pre-create days 1, 3, 5.
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=1, iso_date="2026-01-01",
    )
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=3, iso_date="2026-01-03",
    )
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=5, iso_date="2026-01-05",
    )

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 3},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    # First missing day is 2; we create 2, then skip 3, create 4,
    # skip 5, create 6. So created=3, skipped=2 (days 3 and 5 visited
    # AFTER the first creation), first=2, last=6.
    assert body["created_count"] == 3
    assert body["skipped_count"] == 2
    assert body["first_created_day"] == 2
    assert body["last_created_day"] == 6

    listing = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    pages = listing.json()
    assert sorted(p["challenge_day"] for p in pages) == [1, 2, 3, 4, 5, 6]


@pytest.mark.asyncio
async def test_auto_generate_caps_at_total_days(client: AsyncClient) -> None:
    """count=120 on a 5-day challenge with 2 existing days creates 3 (3..5)."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client, total_days=5, start_date="2026-01-01")

    # Days 1 and 2 already exist.
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=1, iso_date="2026-01-01",
    )
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=2, iso_date="2026-01-02",
    )

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 120},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["created_count"] == 3
    assert body["first_created_day"] == 3
    assert body["last_created_day"] == 5

    # Calling again produces nothing — challenge is now full.
    again = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 5},
    )
    assert again.status_code == 201, again.text
    body2 = again.json()
    assert body2 == {
        "created_count": 0,
        "skipped_count": 0,
        "first_created_day": None,
        "last_created_day": None,
    }


@pytest.mark.asyncio
async def test_auto_generate_idempotent_retry(client: AsyncClient) -> None:
    """Calling auto-generate twice with the same body never creates duplicates."""

    await _create_template(client)
    ch = await _create_challenge(client, total_days=10, start_date="2026-01-01")

    first = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 4},
    )
    assert first.status_code == 201, first.text
    assert first.json()["created_count"] == 4

    # Same body: the walker hits days 5..8 (the first 4 missing).
    second = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 4},
    )
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["created_count"] == 4
    assert second_body["first_created_day"] == 5
    assert second_body["last_created_day"] == 8

    # Total pages: 8, no duplicates.
    listing = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    pages = listing.json()
    days = sorted(p["challenge_day"] for p in pages)
    assert days == [1, 2, 3, 4, 5, 6, 7, 8]


# ---------------------------------------------------------------------------
# Validation / guardrails
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_count", [0, -1, 121, 1000])
async def test_auto_generate_count_out_of_range_returns_422(
    client: AsyncClient,
    bad_count: int,
) -> None:
    """Counts outside [1, 120] trip Pydantic's ge/le validators (422)."""

    await _create_template(client)
    ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": bad_count},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_auto_generate_missing_count_returns_422(client: AsyncClient) -> None:
    """Empty body — Pydantic's required-field validator fires (422)."""

    await _create_template(client)
    ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_auto_generate_unknown_challenge_returns_404(
    client: AsyncClient,
) -> None:
    """Random UUID challenge_id → 404 (existence-non-leak)."""

    response = await client.post(
        f"/api/v1/challenges/{uuid.uuid4()}/pages/auto-generate",
        json={"count": 5},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_auto_generate_cross_user_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_challenge: Any,
) -> None:
    """Another user's challenge → 404 (cross-user guardrail)."""

    other_ch = await make_challenge(other_user)

    response = await client.post(
        f"/api/v1/challenges/{other_ch.id}/pages/auto-generate",
        json={"count": 5},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_auto_generate_no_template_resolvable_returns_422(
    client: AsyncClient,
) -> None:
    """Empty challenge + zero templates → 422 with actionable detail.

    The bulk endpoint cannot pick a template out of thin air. The
    single-create dialog handles this case explicitly (it asks the
    user for a template_id), so we direct the caller there.
    """

    # NO template created — the fallback resolution returns None.
    ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 5},
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    if isinstance(detail, str):
        assert "template" in detail.lower()


@pytest.mark.asyncio
async def test_auto_generate_multiple_templates_no_pages_returns_422(
    client: AsyncClient,
) -> None:
    """Two templates and zero pages → fallback is ambiguous → 422."""

    await _create_template(client, name="a")
    await _create_template(client, name="b")
    ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 3},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_auto_generate_picks_last_pages_template(
    client: AsyncClient,
) -> None:
    """When >1 templates exist but a page is already pinned, bulk reuses that template."""

    tpl_a = await _create_template(client, name="a")
    tpl_b = await _create_template(client, name="b")
    ch = await _create_challenge(client, total_days=10, start_date="2026-01-01")

    # Pin tpl_b through a manual create.
    await _create_page(
        client, ch["id"], tpl_b["id"], challenge_day=1, iso_date="2026-01-01",
    )

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages/auto-generate",
        json={"count": 3},
    )
    assert response.status_code == 201, response.text

    listing = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    pages = listing.json()
    new_pages = [p for p in pages if p["challenge_day"] != 1]
    assert all(p["template_id"] == tpl_b["id"] for p in new_pages)
    # And tpl_a remained untouched.
    assert all(p["template_id"] != tpl_a["id"] for p in new_pages)
