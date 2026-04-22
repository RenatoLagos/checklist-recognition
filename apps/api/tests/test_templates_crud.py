"""End-to-end tests for the ``/api/v1/templates`` CRUD surface.

Every test runs against the disposable test DB via the ``client``
fixture (which fires the real FastAPI lifespan, so the seed user is
guaranteed to exist) and the per-test savepoint-wrapped ``db_session``
fixture (so state from one test never leaks into the next).

The assertions are pinned at the **wire boundary**: request-in,
response-out. Internal bookkeeping (ORM attributes, SQLAlchemy flush
order) is intentionally not poked here — the contract under test is
"what does the HTTP API do", not "how does the handler do it". Handler
internals get their own targeted coverage in
``test_template_version_bumping.py``.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.template import Template
from daymark_api.models.user import User


async def _create_template_via_api(
    client: AsyncClient,
    *,
    name: str = "Tpl",
    title: str = "Title",
    **overrides: object,
) -> dict[str, object]:
    """Create a template via POST and return the parsed JSON body.

    Helper that keeps individual tests focused on the behavior they
    care about — most tests need a seeded template but not the POST
    payload gymnastics that produce it.
    """

    payload: dict[str, object] = {"name": name, "title": title, **overrides}
    response = await client.post("/api/v1/templates", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_create_template_returns_201_with_shape(client: AsyncClient) -> None:
    """POST with a valid body returns 201 and the pinned :class:`TemplateRead` shape."""

    payload = {
        "name": "daily",
        "title": "Habitos diarios",
        "subtitle": "Semana 1",
        "paper_size": "A4",
        "language": "es",
        "layout_config": {"margin_mm": 10},
    }
    response = await client.post("/api/v1/templates", json=payload)

    assert response.status_code == 201, response.text
    body = response.json()

    # Server-assigned fields populated.
    assert isinstance(body["id"], str) and len(body["id"]) == 36
    assert body["version"] == 1
    assert body["is_active"] is True
    assert isinstance(body["created_at"], str)
    assert isinstance(body["updated_at"], str)

    # Echo of the request.
    assert body["name"] == "daily"
    assert body["title"] == "Habitos diarios"
    assert body["subtitle"] == "Semana 1"
    assert body["paper_size"] == "A4"
    assert body["language"] == "es"
    assert body["layout_config"] == {"margin_mm": 10}

    # Nested array is always present — empty for a freshly created row.
    assert body["items"] == []

    # ``user_id`` is deliberately not on the wire (v1 single-user).
    assert "user_id" not in body


@pytest.mark.asyncio
async def test_get_templates_excludes_inactive_by_default(
    client: AsyncClient,
) -> None:
    """``GET /templates`` filters out ``is_active=False`` by default."""

    active = await _create_template_via_api(client, name="active", title="Active")
    soft_deleted = await _create_template_via_api(
        client,
        name="gone",
        title="Gone",
    )
    delete_response = await client.delete(
        f"/api/v1/templates/{soft_deleted['id']}",
    )
    assert delete_response.status_code == 204

    list_response = await client.get("/api/v1/templates")
    assert list_response.status_code == 200
    ids = [row["id"] for row in list_response.json()]

    assert active["id"] in ids
    assert soft_deleted["id"] not in ids


@pytest.mark.asyncio
async def test_get_templates_include_inactive_query_flag(
    client: AsyncClient,
) -> None:
    """``?include_inactive=true`` surfaces soft-deleted rows in the list."""

    kept = await _create_template_via_api(client, name="kept", title="Kept")
    hidden = await _create_template_via_api(client, name="hidden", title="Hidden")
    delete_response = await client.delete(f"/api/v1/templates/{hidden['id']}")
    assert delete_response.status_code == 204

    response = await client.get(
        "/api/v1/templates",
        params={"include_inactive": "true"},
    )
    assert response.status_code == 200
    ids = [row["id"] for row in response.json()]

    assert kept["id"] in ids
    assert hidden["id"] in ids


@pytest.mark.asyncio
async def test_get_template_by_id_returns_soft_deleted(client: AsyncClient) -> None:
    """Detail reads ignore ``is_active`` (ADR-011).

    A soft-deleted template must still be fetchable by ID — page
    history views reconstruct layouts from stored ``template_version``
    snapshots and need the template row to resolve.
    """

    created = await _create_template_via_api(client, name="hist", title="History")
    delete_response = await client.delete(f"/api/v1/templates/{created['id']}")
    assert delete_response.status_code == 204

    response = await client.get(f"/api/v1/templates/{created['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == created["id"]
    assert body["is_active"] is False


@pytest.mark.asyncio
async def test_patch_template_partial_leaves_untouched_fields_alone(
    client: AsyncClient,
) -> None:
    """PATCH with a single key must leave every other column untouched.

    Pins the :meth:`model_dump(exclude_unset=True)` contract: omitted
    fields in the request body MUST NOT overwrite existing column
    values with :class:`None`.
    """

    created = await _create_template_via_api(
        client,
        name="orig-name",
        title="Orig Title",
        subtitle="Orig sub",
        layout_config={"margin_mm": 10},
    )

    response = await client.patch(
        f"/api/v1/templates/{created['id']}",
        json={"title": "Updated Title"},
    )
    assert response.status_code == 200
    body = response.json()

    # Changed.
    assert body["title"] == "Updated Title"
    # Untouched.
    assert body["name"] == "orig-name"
    assert body["subtitle"] == "Orig sub"
    assert body["layout_config"] == {"margin_mm": 10}
    assert body["paper_size"] == created["paper_size"]
    assert body["language"] == created["language"]
    # Non-layout PATCH leaves ``version`` alone.
    assert body["version"] == created["version"]


@pytest.mark.asyncio
async def test_delete_template_soft_deletes_and_returns_204(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """DELETE flips ``is_active`` to False and returns 204 with an empty body."""

    created = await _create_template_via_api(client, name="del", title="Del")

    response = await client.delete(f"/api/v1/templates/{created['id']}")
    assert response.status_code == 204
    # 204 responses carry no body — neither the FastAPI response class nor
    # httpx fabricate one. Asserting empty content pins that contract.
    assert response.content == b""

    # Row still present in the DB — hard-delete would be a bug.
    row_count = await db_session.scalar(
        select(func.count()).select_from(Template).where(Template.id == created["id"]),
    )
    assert row_count == 1

    # Second DELETE is idempotent: already-inactive row does not 404.
    second = await client.delete(f"/api/v1/templates/{created['id']}")
    assert second.status_code == 204


@pytest.mark.asyncio
async def test_cross_user_template_returns_404(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """A template owned by a different user must return 404, not 403.

    Seeds a second :class:`User` row directly via the ORM (no fixture
    — Phase 5 will centralize multi-user fixtures), inserts a template
    owned by that user, and confirms the authenticated request cannot
    see it on GET by ID. Returning 404 (not 403) is the existence-
    non-leak rule: a 403 would confirm the template exists but is off-
    limits, which is exactly the information a cross-tenant probe is
    looking for.
    """

    other_user = User(email="other@test.com", display_name="other")
    db_session.add(other_user)
    await db_session.commit()

    other_template = Template(
        user_id=other_user.id,
        name="other-user-template",
        title="Other User Template",
    )
    db_session.add(other_template)
    await db_session.commit()

    response = await client.get(f"/api/v1/templates/{other_template.id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Template not found"}


@pytest.mark.asyncio
async def test_create_rejects_client_provided_user_id(client: AsyncClient) -> None:
    """POST with a ``user_id`` in the body must return 422.

    :class:`~daymark_api.schemas.templates.TemplateCreate` inherits
    ``extra="forbid"`` from :class:`StrictModel`, so any undeclared
    field — including the server-controlled ``user_id`` — causes a
    validation error. This is the guardrail against client-supplied
    forged ownership.
    """

    import uuid as _uuid

    payload = {
        "name": "forge",
        "title": "Forge",
        "user_id": str(_uuid.uuid4()),
    }
    response = await client.post("/api/v1/templates", json=payload)

    assert response.status_code == 422
    # FastAPI's default 422 body lists errors under ``detail``; we only
    # check it mentions the offending field so the test does not over-
    # constrain the error shape.
    assert "user_id" in response.text


@pytest.mark.asyncio
async def test_user_id_never_in_response(client: AsyncClient) -> None:
    """Every ``/templates`` response must omit ``user_id`` from its body.

    Covers list, detail, and create paths. Keeping ``user_id`` off the
    wire is the first thing a multi-user migration will have to walk
    back if it leaks; the test pins it for all three response paths so
    a future handler change cannot silently expose it.
    """

    created = await _create_template_via_api(client, name="no-uid", title="No UID")
    assert "user_id" not in created

    list_response = await client.get("/api/v1/templates")
    assert list_response.status_code == 200
    for row in list_response.json():
        assert "user_id" not in row

    detail_response = await client.get(f"/api/v1/templates/{created['id']}")
    assert detail_response.status_code == 200
    assert "user_id" not in detail_response.json()
