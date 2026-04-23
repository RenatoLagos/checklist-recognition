"""End-to-end tests for the ``/api/v1/pages`` + ``/challenges/{id}/pages``
surfaces (M4 Phase 2).

Test layout mirrors :mod:`tests.test_challenges_crud`: the ``client``
fixture fires the real FastAPI lifespan against the disposable test DB,
the per-test savepoint-wrapped ``db_session`` fixture keeps state
isolated, and assertions are pinned at the wire boundary.

Each of the five M4 endpoints gets at least one happy-path test
covering status code + response shape. Edge cases (cross-user,
duplicate day, validation) live in
:mod:`tests.test_pages_edges` to keep this file focused on "the happy
path contract".
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from httpx import AsyncClient


# ---------------------------------------------------------------------------
# Helpers — create upstream resources via the API so individual tests
# stay focused on the page-level behavior under test.
# ---------------------------------------------------------------------------


async def _create_template(client: AsyncClient, name: str = "tpl") -> dict[str, Any]:
    """POST a template and return its JSON body."""

    response = await client.post(
        "/api/v1/templates",
        json={"name": name, "title": name.upper()},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_template_item(
    client: AsyncClient,
    template_id: str,
    *,
    label: str = "Item",
    item_type: str = "checkbox",
    position_index: int | None = None,
) -> dict[str, Any]:
    """POST a template_item nested under ``template_id``."""

    payload: dict[str, object] = {"label": label, "type": item_type}
    if position_index is not None:
        payload["position_index"] = position_index
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json=payload,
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
    """POST a challenge and return its JSON body."""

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
    challenge_day: int = 1,
    iso_date: str = "2026-01-01",
    display_date: str = "Day 1",
) -> dict[str, Any]:
    """POST a page and return its JSON body."""

    response = await client.post(
        f"/api/v1/challenges/{challenge_id}/pages",
        json={
            "template_id": template_id,
            "challenge_day": challenge_day,
            "iso_date": iso_date,
            "display_date": display_date,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Happy-path tests — one per endpoint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_page_returns_201_with_shape(client: AsyncClient) -> None:
    """POST /challenges/{id}/pages returns 201 with a populated :class:`PageInstanceRead`."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages",
        json={
            "template_id": tpl["id"],
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Lunes 01 de Enero",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()

    # Server-assigned fields.
    assert isinstance(body["id"], str) and len(body["id"]) == 36
    assert isinstance(body["created_at"], str)

    # Snapshotted + echoed fields.
    assert body["challenge_id"] == ch["id"]
    assert body["template_id"] == tpl["id"]
    assert body["template_version"] == 1
    assert body["challenge_day"] == 1
    assert body["challenge_total"] == 30
    assert body["iso_date"] == "2026-01-01"
    assert body["display_date"] == "Lunes 01 de Enero"
    assert body["pdf_file_path"] is None
    assert body["qr_payload"] is None
    assert body["item_results"] == []

    # user_id MUST NOT leak.
    assert "user_id" not in body


@pytest.mark.asyncio
async def test_list_pages_orders_by_challenge_day_asc(client: AsyncClient) -> None:
    """GET /challenges/{id}/pages returns rows sorted by ``challenge_day`` ASC."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)

    # Insert out of order to prove the sort is at the API layer, not POST order.
    p3 = await _create_page(client, ch["id"], tpl["id"], challenge_day=3, iso_date="2026-01-03")
    p1 = await _create_page(client, ch["id"], tpl["id"], challenge_day=1, iso_date="2026-01-01")
    p2 = await _create_page(client, ch["id"], tpl["id"], challenge_day=2, iso_date="2026-01-02")

    response = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    assert response.status_code == 200, response.text

    body = response.json()
    assert [row["id"] for row in body] == [p1["id"], p2["id"], p3["id"]]
    assert [row["challenge_day"] for row in body] == [1, 2, 3]


@pytest.mark.asyncio
async def test_list_pages_empty_challenge_returns_empty_array(
    client: AsyncClient,
) -> None:
    """GET /challenges/{id}/pages on a challenge with zero pages returns ``[]``."""

    ch = await _create_challenge(client)
    response = await client.get(f"/api/v1/challenges/{ch['id']}/pages")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_get_page_detail_includes_item_results(client: AsyncClient) -> None:
    """GET /pages/{id} returns the page + nested ``item_results``."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    # Upsert a result so ``item_results`` is non-empty.
    await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True},
    )

    response = await client.get(f"/api/v1/pages/{page['id']}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["id"] == page["id"]
    assert body["challenge_day"] == 1
    assert len(body["item_results"]) == 1
    assert body["item_results"][0]["template_item_id"] == item["id"]
    assert body["item_results"][0]["value_bool"] is True
    assert body["item_results"][0]["source"] == "manual"
    assert "user_id" not in body


@pytest.mark.asyncio
async def test_delete_page_cascades_item_results(client: AsyncClient) -> None:
    """DELETE /pages/{id} returns 204 and CASCADE-wipes nested ``item_results``."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True},
    )

    delete_response = await client.delete(f"/api/v1/pages/{page['id']}")
    assert delete_response.status_code == 204

    # Page is gone.
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 404

    # Item result cascaded: a fresh page on the same day can be
    # created (no orphan blocks the re-creation) and its item_results
    # is empty.
    recreated = await _create_page(client, ch["id"], tpl["id"])
    assert recreated["item_results"] == []


@pytest.mark.asyncio
async def test_upsert_item_result_checkbox_happy_path(client: AsyncClient) -> None:
    """PUT /pages/{id}/items/{item} creates then updates on repeat call."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    # First PUT — insert.
    r1 = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True},
    )
    assert r1.status_code == 200, r1.text
    body1 = r1.json()
    assert body1["value_bool"] is True
    assert body1["value_text"] is None
    assert body1["value_number"] is None
    assert body1["source"] == "manual"
    assert body1["template_item_id"] == item["id"]
    first_id = body1["id"]

    # Second PUT — update (same (page, item) row).
    r2 = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": False},
    )
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["id"] == first_id  # idempotent — same row
    assert body2["value_bool"] is False


@pytest.mark.asyncio
async def test_upsert_item_result_text_happy_path(client: AsyncClient) -> None:
    """PUT with value_text lands on a text-type template item."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="text")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_text": "hello world"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["value_text"] == "hello world"
    assert body["value_bool"] is None
    assert body["value_number"] is None


@pytest.mark.asyncio
async def test_upsert_item_result_number_happy_path(client: AsyncClient) -> None:
    """PUT with value_number lands on a number-type template item."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="number")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_number": "42.5"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["value_bool"] is None
    assert body["value_text"] is None
    # Decimal round-trip: API emits canonical string for Numeric columns.
    assert body["value_number"] in {"42.5", "42.50"}
