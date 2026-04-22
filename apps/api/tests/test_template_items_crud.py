"""End-to-end tests for the nested ``/templates/{id}/items`` CRUD surface.

Covers every non-reorder item mutation path — ``POST`` (with and
without an explicit ``position_index``), ``PATCH`` (partial),
``DELETE`` (hard delete), and the cross-scope / forgery guardrails.
Reorder atomicity and the schema-layer duplicate validation live in
``test_template_items_reorder.py`` so a regression immediately
localizes to "CRUD" vs "reorder".

Every test runs against the disposable test DB via the ``client``
fixture (real FastAPI lifespan, seed user guaranteed) and the per-test
savepoint-wrapped ``db_session`` fixture (state rolls back between
tests). Assertions are pinned at the HTTP boundary: request-in,
response-out. Direct DB assertions (``db_session.get(...)``) only
appear when the test MUST prove a DB-side effect the wire response
does not expose — e.g. "the row is gone after DELETE" or "the parent
template's version was bumped".
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User


async def _create_template(
    client: AsyncClient,
    *,
    name: str = "items-host",
    title: str = "Items Host",
    **overrides: object,
) -> dict[str, Any]:
    """Create a template via POST and return the parsed JSON body.

    Kept tiny on purpose — the tests care about items, not template
    fields, so every test uses a minimal parent template unless it
    explicitly needs to override something.
    """

    payload: dict[str, object] = {"name": name, "title": title, **overrides}
    response = await client.post("/api/v1/templates", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_item(
    client: AsyncClient,
    template_id: str,
    *,
    label: str = "cell",
    type: str = "checkbox",
    **overrides: object,
) -> dict[str, Any]:
    """POST a template item and return the parsed JSON body."""

    payload: dict[str, object] = {"label": label, "type": type, **overrides}
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_create_item_with_auto_position_index(client: AsyncClient) -> None:
    """POST without ``position_index`` appends at 0, then max+1, then max+1 again.

    Pins the "auto position" rule: the first item of a fresh template
    lands at index ``0``; every subsequent insert without an explicit
    index picks ``max(existing.position_index) + 1``. Mis-implementing
    this as "count of items" would be wrong the first time a user
    deletes an item (count drops, next insert collides).
    """

    template = await _create_template(client, name="auto", title="Auto")

    first = await _create_item(client, template["id"], label="first")
    assert first["position_index"] == 0

    second = await _create_item(client, template["id"], label="second")
    assert second["position_index"] == 1

    # Insert at explicit index 9 to create a gap, then check that the
    # next auto-position picks 10 (max+1) not 2 (count).
    _ = await _create_item(
        client,
        template["id"],
        label="jumped",
        position_index=9,
    )
    third_auto = await _create_item(client, template["id"], label="after-gap")
    assert third_auto["position_index"] == 10


@pytest.mark.asyncio
async def test_create_item_with_explicit_position_index(client: AsyncClient) -> None:
    """An explicit ``position_index`` in the payload is honored as-is."""

    template = await _create_template(client, name="explicit", title="Explicit")

    item = await _create_item(
        client,
        template["id"],
        label="at-5",
        position_index=5,
    )
    assert item["position_index"] == 5


@pytest.mark.asyncio
async def test_create_item_returns_201_and_bumps_template_version(
    client: AsyncClient,
) -> None:
    """Create returns 201 with the pinned :class:`TemplateItemRead` shape and bumps parent version.

    ADR-010 / ADR-013: any item mutation is a new layout version.
    Template starts at ``version=1``; after the first item POST the
    parent becomes ``version=2``.
    """

    template = await _create_template(client, name="bumpy", title="Bumpy")
    assert template["version"] == 1

    response = await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={
            "label": "Agua 2L",
            "description": "Botella grande",
            "type": "checkbox",
            "roi_config": {"bbox": [0, 0, 10, 10]},
            "is_required": True,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()

    # Server-assigned / echoed fields.
    assert isinstance(body["id"], str) and len(body["id"]) == 36
    assert body["label"] == "Agua 2L"
    assert body["description"] == "Botella grande"
    assert body["type"] == "checkbox"
    assert body["position_index"] == 0
    assert body["roi_config"] == {"bbox": [0, 0, 10, 10]}
    assert body["is_required"] is True
    assert body["is_active"] is True

    # ``user_id`` must not be on the wire for items either — the owner
    # is implied by the auth context + parent template's ownership.
    assert "user_id" not in body

    # Parent version bumped.
    parent = await client.get(f"/api/v1/templates/{template['id']}")
    assert parent.status_code == 200
    assert parent.json()["version"] == 2


@pytest.mark.asyncio
async def test_patch_item_partial_leaves_untouched_fields(
    client: AsyncClient,
) -> None:
    """PATCH with a single key must leave every other column untouched.

    Mirrors the template PATCH contract: ``model_dump(exclude_unset=True)``
    means omitted fields never overwrite existing values. A regression
    here would silently blank out ``description`` or
    ``position_index`` on a caller's innocent label rename.
    """

    template = await _create_template(client, name="patchy", title="Patchy")
    item = await _create_item(
        client,
        template["id"],
        label="orig-label",
        description="orig-desc",
        position_index=3,
        roi_config={"bbox": [1, 2, 3, 4]},
        is_required=True,
    )

    response = await client.patch(
        f"/api/v1/templates/{template['id']}/items/{item['id']}",
        json={"label": "new-label"},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # Changed.
    assert body["label"] == "new-label"
    # Untouched.
    assert body["description"] == "orig-desc"
    assert body["position_index"] == 3
    assert body["roi_config"] == {"bbox": [1, 2, 3, 4]}
    assert body["is_required"] is True
    assert body["type"] == item["type"]


@pytest.mark.asyncio
async def test_patch_item_bumps_template_version(client: AsyncClient) -> None:
    """Any item PATCH — even a single-field rename — bumps the parent version.

    This is the "unconditional bump on item mutation" rule from
    ADR-010 / ADR-013. Unlike the template PATCH path (where only
    layout fields bump), item changes are ALWAYS layout changes — the
    printed page either gains / loses / relabels a cell, and that's a
    new version.
    """

    template = await _create_template(client, name="bump-on-patch", title="Bump On Patch")
    item = await _create_item(client, template["id"], label="x")

    # After the create the parent is already at version 2 (create-bumps).
    parent = await client.get(f"/api/v1/templates/{template['id']}")
    assert parent.json()["version"] == 2

    response = await client.patch(
        f"/api/v1/templates/{template['id']}/items/{item['id']}",
        json={"label": "renamed"},
    )
    assert response.status_code == 200

    parent = await client.get(f"/api/v1/templates/{template['id']}")
    assert parent.json()["version"] == 3


@pytest.mark.asyncio
async def test_delete_item_hard_deletes_and_bumps_version(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """DELETE hard-deletes the row (per ADR-011) and bumps the parent version.

    Pins two facts at once:

    1. The row is physically GONE from ``template_items`` after the
       delete — not merely flagged ``is_active=False``. Items do NOT
       use soft-delete semantics (templates do; items and challenges
       don't — see ADR-011).
    2. The parent template's ``version`` was incremented — an item
       removal is a layout change.
    """

    template = await _create_template(client, name="delish", title="Delish")
    item = await _create_item(client, template["id"], label="goner")

    # Record version after create (should be 2: 1 from init, +1 from create).
    parent_after_create = await client.get(f"/api/v1/templates/{template['id']}")
    version_before_delete = parent_after_create.json()["version"]
    assert version_before_delete == 2

    response = await client.delete(
        f"/api/v1/templates/{template['id']}/items/{item['id']}",
    )
    assert response.status_code == 204
    assert response.content == b""

    # Row gone at the DB level.
    row_count = await db_session.scalar(
        select(func.count())
        .select_from(TemplateItem)
        .where(TemplateItem.id == item["id"]),
    )
    assert row_count == 0

    # Parent version bumped.
    parent_after_delete = await client.get(f"/api/v1/templates/{template['id']}")
    assert parent_after_delete.json()["version"] == version_before_delete + 1


@pytest.mark.asyncio
async def test_foreign_item_on_other_template_returns_404(
    client: AsyncClient,
) -> None:
    """An item owned by template A must 404 when addressed via template B.

    This is the "foreign item" guard — the user owns BOTH templates
    and the item, but is trying to reach item-of-A via B's path. The
    item fetch is scoped by ``template_id = parent.id`` so the response
    is a 404 rather than a misleading 200 or a cross-parent mutation.
    """

    tpl_a = await _create_template(client, name="tpl-a", title="A")
    tpl_b = await _create_template(client, name="tpl-b", title="B")
    item_a = await _create_item(client, tpl_a["id"], label="in-a")

    # PATCH via B's path → 404.
    patch_response = await client.patch(
        f"/api/v1/templates/{tpl_b['id']}/items/{item_a['id']}",
        json={"label": "sneak"},
    )
    assert patch_response.status_code == 404
    assert patch_response.json() == {"detail": "Template item not found"}

    # DELETE via B's path → 404.
    delete_response = await client.delete(
        f"/api/v1/templates/{tpl_b['id']}/items/{item_a['id']}",
    )
    assert delete_response.status_code == 404
    assert delete_response.json() == {"detail": "Template item not found"}


@pytest.mark.asyncio
async def test_cross_user_template_items_returns_404(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Another user's template and its items MUST be invisible via this user's session.

    Seeds a second :class:`User` and template + item directly via ORM
    (no second-client fixture yet — Phase 5 will centralize that) and
    hits each item route with the seeded user's session. Every route
    must return 404 — we never leak existence across tenants.
    """

    other_user = User(email="stranger@test.com", display_name="stranger")
    db_session.add(other_user)
    await db_session.commit()

    other_template = Template(
        user_id=other_user.id,
        name="other-owner",
        title="Other Owner",
    )
    db_session.add(other_template)
    await db_session.commit()

    other_item = TemplateItem(
        template_id=other_template.id,
        label="invisible",
        type="checkbox",
        position_index=0,
    )
    db_session.add(other_item)
    await db_session.commit()

    # POST an item under the other user's template → 404 (parent scope fails).
    post_response = await client.post(
        f"/api/v1/templates/{other_template.id}/items",
        json={"label": "sneaky", "type": "checkbox"},
    )
    assert post_response.status_code == 404
    assert post_response.json() == {"detail": "Template not found"}

    # PATCH the other user's item via its real parent → still 404.
    patch_response = await client.patch(
        f"/api/v1/templates/{other_template.id}/items/{other_item.id}",
        json={"label": "hijack"},
    )
    assert patch_response.status_code == 404
    assert patch_response.json() == {"detail": "Template not found"}

    # DELETE likewise → 404.
    delete_response = await client.delete(
        f"/api/v1/templates/{other_template.id}/items/{other_item.id}",
    )
    assert delete_response.status_code == 404
    assert delete_response.json() == {"detail": "Template not found"}


@pytest.mark.asyncio
async def test_create_rejects_client_provided_template_id(
    client: AsyncClient,
) -> None:
    """POST with a ``template_id`` in the body returns 422.

    :class:`~daymark_api.schemas.templates.TemplateItemCreate` inherits
    ``extra="forbid"`` from :class:`StrictModel` — the parent template
    is derived from the URL path, never from the body. A client trying
    to forge the parent via the body gets a clean validation error,
    not a silent override.
    """

    template = await _create_template(client, name="strict", title="Strict")
    import uuid as _uuid

    response = await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={
            "label": "forged",
            "type": "checkbox",
            "template_id": str(_uuid.uuid4()),
        },
    )

    assert response.status_code == 422
    assert "template_id" in response.text


@pytest.mark.asyncio
async def test_user_id_never_in_item_response(client: AsyncClient) -> None:
    """No item response payload includes ``user_id``.

    Covers POST, PATCH, and the embedded-under-template path. Keeping
    ``user_id`` off the wire is the first wire-shape concession a
    future multi-user migration would have to walk back.
    """

    template = await _create_template(client, name="no-uid", title="No UID")

    create_response = await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={"label": "x", "type": "checkbox"},
    )
    assert create_response.status_code == 201
    created = create_response.json()
    assert "user_id" not in created

    patch_response = await client.patch(
        f"/api/v1/templates/{template['id']}/items/{created['id']}",
        json={"label": "y"},
    )
    assert patch_response.status_code == 200
    assert "user_id" not in patch_response.json()

    # Also check the embedded-under-template list path.
    detail_response = await client.get(f"/api/v1/templates/{template['id']}")
    assert detail_response.status_code == 200
    for embedded_item in detail_response.json()["items"]:
        assert "user_id" not in embedded_item
