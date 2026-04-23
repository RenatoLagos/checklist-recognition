"""Edge-case and guardrail tests for the M4 pages surface.

Covers:

* **Cross-user guardrails** (spec ``api/cross-user-guardrails``) —
  every user-scoped page/item-result endpoint returns 404 (not 403)
  when the target belongs to a different user. We use the fixtures in
  :mod:`tests.conftest` (``other_user``, ``make_template``,
  ``make_challenge``, ``make_template_item``, ``make_page_instance``)
  to seed the "other user" rows directly through the DB — going
  through the API would be impossible because the API is authed as
  the seeded user by design.

* **Duplicate-day conflict** (spec R4 on error-handling) — the
  ``uq_page_instances_challenge_day`` UNIQUE catches a double-POST
  for the same day, router maps to 409.

* **Validation errors** (spec R4 on api-page-instances / R3 on
  api-item-results) — ``challenge_day > total_days`` → 422;
  exactly-one-of violations on PUT → 422; type mismatch
  (boolean item + text value) → 422.

* **404 on unknown page / template_item IDs** — random UUIDs that
  don't exist return 404 with the standard ``{"detail": "..."}``
  shape.

* **OpenAPI smoke** — extends the existing smoke tests by asserting
  the page-domain schemas are registered in ``components.schemas``.

All tests run against the per-test savepoint-wrapped ``db_session``
so cross-test state never bleeds.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from httpx import AsyncClient


# ---------------------------------------------------------------------------
# API helpers (seeded user)
# ---------------------------------------------------------------------------


async def _create_template(client: AsyncClient, name: str = "tpl") -> dict[str, Any]:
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
    item_type: str = "checkbox",
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={"label": "Item", "type": item_type},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(
    client: AsyncClient,
    *,
    total_days: int = 30,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/challenges",
        json={
            "name": "ch",
            "total_days": total_days,
            "start_date": "2026-01-01",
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
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/challenges/{challenge_id}/pages",
        json={
            "template_id": template_id,
            "challenge_day": challenge_day,
            "iso_date": iso_date,
            "display_date": f"Day {challenge_day}",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 404 on unknown IDs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_unknown_page_returns_404(client: AsyncClient) -> None:
    """GET /pages/{random-uuid} returns 404 with the standard shape."""

    response = await client.get(f"/api/v1/pages/{uuid.uuid4()}")
    assert response.status_code == 404
    body = response.json()
    assert "detail" in body


@pytest.mark.asyncio
async def test_delete_unknown_page_returns_404(client: AsyncClient) -> None:
    """DELETE /pages/{random-uuid} returns 404."""

    response = await client.delete(f"/api/v1/pages/{uuid.uuid4()}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_pages_on_unknown_challenge_returns_404(
    client: AsyncClient,
) -> None:
    """GET /challenges/{random-uuid}/pages returns 404 (not empty 200)."""

    response = await client.get(f"/api/v1/challenges/{uuid.uuid4()}/pages")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 409 on duplicate day
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_duplicate_day_returns_409(client: AsyncClient) -> None:
    """POST twice for ``(challenge_id, challenge_day)`` → second call 409."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)

    # First POST — 201.
    first = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages",
        json={
            "template_id": tpl["id"],
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Day 1",
        },
    )
    assert first.status_code == 201, first.text

    # Second POST with same challenge_day — 409.
    second = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages",
        json={
            "template_id": tpl["id"],
            "challenge_day": 1,
            "iso_date": "2026-01-02",
            "display_date": "Day 1 again",
        },
    )
    assert second.status_code == 409, second.text
    body = second.json()
    assert "detail" in body
    # Detail should mention the day for operator / UI surfacing.
    assert "challenge_day=1" in body["detail"] or "day" in body["detail"].lower()


# ---------------------------------------------------------------------------
# 422 on validation failures
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_page_day_beyond_total_days_returns_422(
    client: AsyncClient,
) -> None:
    """POST with ``challenge_day > challenge.total_days`` returns 422."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client, total_days=7)

    response = await client.post(
        f"/api/v1/challenges/{ch['id']}/pages",
        json={
            "template_id": tpl["id"],
            "challenge_day": 8,
            "iso_date": "2026-01-08",
            "display_date": "Day 8",
        },
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    # Accept either string or FastAPI validation-errors list — the
    # router raises HTTPException(detail=str).
    if isinstance(detail, str):
        assert "challenge_day" in detail
        assert "total_days" in detail


@pytest.mark.asyncio
async def test_upsert_item_result_wrong_value_column_returns_422(
    client: AsyncClient,
) -> None:
    """PUT value_text to a checkbox item → 422 (type mismatch)."""

    tpl = await _create_template(client)
    # item.type = "checkbox" — payload will send value_text.
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_text": "this is not a bool"},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_upsert_item_result_zero_values_returns_422(
    client: AsyncClient,
) -> None:
    """PUT with no value_* field returns 422 (exactly-one violation)."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_upsert_item_result_two_values_returns_422(
    client: AsyncClient,
) -> None:
    """PUT with two value_* fields set → 422 (exactly-one violation)."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True, "value_text": "extra"},
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_upsert_rejects_source_from_wire(client: AsyncClient) -> None:
    """PUT with ``source`` in the body → 422 (StrictModel.extra='forbid')."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True, "source": "cv"},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# Cross-user guardrails — spec api/cross-user-guardrails
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cross_user_list_challenge_pages_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
    make_challenge: Any,
) -> None:
    """GET /challenges/{other-users-id}/pages returns 404 (not empty 200)."""

    tpl = await make_template(other_user)
    ch = await make_challenge(other_user)

    response = await client.get(f"/api/v1/challenges/{ch.id}/pages")
    assert response.status_code == 404

    # And the template belongs to other_user too — proves the fixtures
    # did what we expect (defensive against factory misuse).
    assert tpl.user_id == other_user.id


@pytest.mark.asyncio
async def test_cross_user_create_page_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
    make_challenge: Any,
) -> None:
    """POST to another user's challenge_id returns 404 without touching DB state."""

    tpl = await make_template(other_user)
    ch = await make_challenge(other_user)

    response = await client.post(
        f"/api/v1/challenges/{ch.id}/pages",
        json={
            "template_id": str(tpl.id),
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Day 1",
        },
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_cross_user_get_page_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
    make_challenge: Any,
    make_page_instance: Any,
) -> None:
    """GET /pages/{other-users-page-id} returns 404."""

    tpl = await make_template(other_user)
    ch = await make_challenge(other_user)
    page = await make_page_instance(template=tpl, challenge=ch)

    response = await client.get(f"/api/v1/pages/{page.id}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_cross_user_delete_page_returns_404_and_leaves_row(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
    make_challenge: Any,
    make_page_instance: Any,
    db_session: Any,
) -> None:
    """DELETE /pages/{other-users-page-id} → 404 AND the row still exists."""

    from daymark_api.models.page_instance import PageInstance

    tpl = await make_template(other_user)
    ch = await make_challenge(other_user)
    page = await make_page_instance(template=tpl, challenge=ch)

    response = await client.delete(f"/api/v1/pages/{page.id}")
    assert response.status_code == 404

    # Still in the DB — the guardrail returned 404 without deleting.
    still_there = await db_session.get(PageInstance, page.id)
    assert still_there is not None


@pytest.mark.asyncio
async def test_cross_user_put_item_result_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
    make_template_item: Any,
    make_challenge: Any,
    make_page_instance: Any,
) -> None:
    """PUT to another user's (page, item) returns 404."""

    tpl = await make_template(other_user)
    item = await make_template_item(tpl, type="checkbox")
    ch = await make_challenge(other_user)
    page = await make_page_instance(template=tpl, challenge=ch)

    response = await client.put(
        f"/api/v1/pages/{page.id}/items/{item.id}",
        json={"value_bool": True},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_put_item_result_with_foreign_template_item_returns_404(
    client: AsyncClient,
) -> None:
    """PUT with a template_item that doesn't belong to the page's template → 404."""

    tpl_a = await _create_template(client, name="a")
    tpl_b = await _create_template(client, name="b")
    item_b = await _create_template_item(client, tpl_b["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page_a = await _create_page(client, ch["id"], tpl_a["id"])

    # item_b belongs to tpl_b, but page_a was rendered from tpl_a.
    # Spec: the template_item.template_id must match page.template_id.
    response = await client.put(
        f"/api/v1/pages/{page_a['id']}/items/{item_b['id']}",
        json={"value_bool": True},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_create_page_with_foreign_template_returns_404(
    client: AsyncClient,
    other_user: Any,
    make_template: Any,
) -> None:
    """POST with a ``template_id`` owned by another user → 404 (not 403)."""

    other_tpl = await make_template(other_user)
    my_ch = await _create_challenge(client)

    response = await client.post(
        f"/api/v1/challenges/{my_ch['id']}/pages",
        json={
            "template_id": str(other_tpl.id),
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Day 1",
        },
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# OpenAPI smoke — page-domain schemas are registered
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_openapi_registers_page_domain_schemas(client: AsyncClient) -> None:
    """``/openapi.json`` exposes every M4 component schema by name.

    Pins the generator contract: a future change that renames or
    inlines one of these schemas breaks the web client's type-gen,
    so failing this test blocks the drift at PR time.
    """

    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    schemas = spec["components"]["schemas"]

    for name in (
        "PageInstanceCreate",
        "PageInstanceRead",
        "ItemResultRead",
        "ItemResultUpsertRequest",
    ):
        assert name in schemas, f"Missing OpenAPI schema: {name}"


@pytest.mark.asyncio
async def test_openapi_page_endpoints_carry_correct_methods(
    client: AsyncClient,
) -> None:
    """Sanity check each M4 endpoint's HTTP method in the OpenAPI tree."""

    response = await client.get("/openapi.json")
    spec = response.json()
    paths = spec["paths"]

    assert "get" in paths["/api/v1/challenges/{challenge_id}/pages"]
    assert "post" in paths["/api/v1/challenges/{challenge_id}/pages"]
    assert "get" in paths["/api/v1/pages/{page_id}"]
    assert "delete" in paths["/api/v1/pages/{page_id}"]
    assert "put" in paths["/api/v1/pages/{page_id}/items/{template_item_id}"]
