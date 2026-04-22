"""Cross-user guardrail tests for the M2 API surface.

The M2 routers (templates, nested template items, challenges) all funnel
their queries through :func:`daymark_api.core.repo.user_scoped_select`,
which pins ``WHERE user_id = :user_id`` on every ``SELECT``. This file
is the **matrix** that proves the guardrail holds on every user-scoped
route — the single test suite a reviewer can read to convince themselves
no endpoint accidentally leaks another tenant's rows.

Two classes of scenarios:

1. **ID-based routes** — a request authenticated as the seeded user
   that targets a row owned by ``other_user`` MUST return 404 (the
   spec's existence-non-leak rule: 403 would confirm the row exists
   but is off-limits, which is exactly what a cross-tenant probe
   wants). These are parametrized in
   :func:`test_cross_user_access_returns_404` so adding a new
   user-scoped route is a one-line parametrize entry, not a full new
   test.

2. **List routes** — ``GET /api/v1/templates`` and ``GET
   /api/v1/challenges`` are user-scoped by default. When only
   ``other_user`` has rows, the seeded user's list call MUST return
   an empty array.

Response-shape assertions live in this file too: every non-empty body
returned by the M2 routers MUST omit ``user_id`` at every level (top
and nested). Keeping the assertion here (rather than scattered across
domain-specific test files) makes the "is user_id exposed anywhere?"
audit a single-file read. The :func:`_assert_no_user_id` helper walks
dicts and lists recursively so nested items arrays are covered too.

All tests run against the per-test savepoint-wrapped :func:`db_session`
so cross-test state never bleeds. The :fixture:`other_user`,
:fixture:`make_template`, :fixture:`make_challenge`, and
:fixture:`make_template_item` fixtures (defined in :mod:`conftest`)
encapsulate the "seed a row owned by someone else" pattern so the
tests stay focused on the wire-boundary assertion.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from daymark_api.models.challenge import Challenge
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _assert_no_user_id(payload: Any) -> None:
    """Recursively walk ``payload`` and assert no ``user_id`` key appears.

    Covers dicts (checks keys, recurses into values) and lists (recurses
    into every element). Primitives short-circuit. A single helper means
    every shape test in this file has the same depth guarantee — adding
    a new nested structure (``items``, ``metadata``, anything) is
    automatically covered without the test author having to remember.

    Parameters:
        payload: Any JSON-serializable value (dict, list, str, int, etc.).

    Raises:
        AssertionError: When a ``user_id`` key is found at any depth.
    """

    if isinstance(payload, dict):
        assert "user_id" not in payload, f"user_id leaked in payload: {payload!r}"
        for value in payload.values():
            _assert_no_user_id(value)
    elif isinstance(payload, list):
        for entry in payload:
            _assert_no_user_id(entry)


async def _create_seeded_template(client: AsyncClient) -> dict[str, Any]:
    """Create a template owned by the seeded user via the API.

    Used by the shape-assertion tests that need a "real" template (with
    a server-generated ID) to probe. Going through the API keeps the
    test's input representative of a normal client flow.
    """

    response = await client.post(
        "/api/v1/templates",
        json={"name": "mine", "title": "Mine"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_seeded_challenge(
    client: AsyncClient,
    *,
    name: str = "my-ch",
    start_date: str = "2026-01-01",
) -> dict[str, Any]:
    """Create a challenge owned by the seeded user via the API."""

    response = await client.post(
        "/api/v1/challenges",
        json={
            "name": name,
            "total_days": 30,
            "start_date": start_date,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Cross-user 404 matrix — ID-based routes (10 routes)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path_template", "body", "needs_item"),
    [
        # --- templates (top-level) ---
        pytest.param(
            "GET",
            "/api/v1/templates/{template_id}",
            None,
            False,
            id="GET /templates/{id}",
        ),
        pytest.param(
            "PATCH",
            "/api/v1/templates/{template_id}",
            {"title": "hack"},
            False,
            id="PATCH /templates/{id}",
        ),
        pytest.param(
            "DELETE",
            "/api/v1/templates/{template_id}",
            None,
            False,
            id="DELETE /templates/{id}",
        ),
        # --- nested items (parent is other user's) ---
        pytest.param(
            "POST",
            "/api/v1/templates/{template_id}/items",
            {"label": "hack", "type": "checkbox"},
            False,
            id="POST /templates/{id}/items",
        ),
        pytest.param(
            "PATCH",
            "/api/v1/templates/{template_id}/items/{item_id}",
            {"label": "hijack"},
            True,
            id="PATCH /templates/{id}/items/{item_id}",
        ),
        pytest.param(
            "DELETE",
            "/api/v1/templates/{template_id}/items/{item_id}",
            None,
            True,
            id="DELETE /templates/{id}/items/{item_id}",
        ),
        pytest.param(
            "POST",
            "/api/v1/templates/{template_id}/items/reorder",
            # Payload body is schema-valid (one entry with a random UUID
            # and a non-negative position_index) so the request clears
            # schema validation and the user-scope check is the one
            # that trips 404. The UUID is made up because the whole
            # point of the test is that the parent template doesn't
            # resolve for this user — the handler never reaches the
            # set-equality check.
            {"items": [{"id": str(uuid.uuid4()), "position_index": 0}]},
            False,
            id="POST /templates/{id}/items/reorder",
        ),
        # --- challenges ---
        pytest.param(
            "GET",
            "/api/v1/challenges/{challenge_id}",
            None,
            False,
            id="GET /challenges/{id}",
        ),
        pytest.param(
            "PATCH",
            "/api/v1/challenges/{challenge_id}",
            {"name": "hack"},
            False,
            id="PATCH /challenges/{id}",
        ),
        pytest.param(
            "DELETE",
            "/api/v1/challenges/{challenge_id}",
            None,
            False,
            id="DELETE /challenges/{id}",
        ),
    ],
)
async def test_cross_user_access_returns_404(
    method: str,
    path_template: str,
    body: dict[str, Any] | None,
    needs_item: bool,
    client: AsyncClient,
    other_user: User,
    make_template: Any,
    make_challenge: Any,
    make_template_item: Any,
) -> None:
    """Every user-scoped ID-based route must 404 on rows owned by ``other_user``.

    The seeded user is authed; the target row is inserted directly via
    ORM fixtures under ``other_user``. The test walks the matrix of
    every ID-based route the M2 surface exposes, formats the path with
    the foreign row's IDs, and asserts the response is a clean 404 —
    never a 403, never a 500, never a 200 with someone else's data.

    Branching:
        * Routes that live under ``/templates/{template_id}/...`` get a
          template owned by ``other_user``. When ``needs_item`` is true,
          an item is seeded under that template so the path can include
          a real ``{item_id}``.
        * Routes that live under ``/challenges/{challenge_id}`` get a
          challenge owned by ``other_user``.

    All three fixtures (:fixture:`make_template`,
    :fixture:`make_challenge`, :fixture:`make_template_item`) share the
    same savepoint as the test client, so the seeded rows disappear on
    teardown with everything else the test touched.
    """

    path: str
    if "template_id" in path_template:
        other_template: Template = await make_template(other_user)
        if needs_item:
            other_item: TemplateItem = await make_template_item(other_template)
            path = path_template.format(
                template_id=other_template.id,
                item_id=other_item.id,
            )
        else:
            path = path_template.format(template_id=other_template.id)
    else:
        other_challenge: Challenge = await make_challenge(other_user)
        path = path_template.format(challenge_id=other_challenge.id)

    response = await client.request(method, path, json=body)

    assert response.status_code == 404, (
        f"{method} {path} returned {response.status_code} (expected 404). "
        f"Body: {response.text}"
    )
    # Body is a ``{"detail": "..."}`` shape — the exact message is
    # router-specific ("Template not found", "Challenge not found",
    # "Template item not found"), but every 404 we emit follows the
    # shared shape defined in ``register_error_handlers``.
    payload = response.json()
    assert "detail" in payload
    assert isinstance(payload["detail"], str)


# ---------------------------------------------------------------------------
# List-route exclusion (GET /templates, GET /challenges)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_templates_excludes_other_user_rows(
    client: AsyncClient,
    other_user: User,
    make_template: Any,
) -> None:
    """``GET /api/v1/templates`` returns ``[]`` when only ``other_user`` has rows.

    The seeded user has no templates of their own (this test does not
    create any). Two templates belong to ``other_user``. The list query
    must return an empty array — the user-scoping filter on the SELECT
    must exclude every foreign row.
    """

    await make_template(other_user, name="foreign-1", title="Foreign 1")
    await make_template(other_user, name="foreign-2", title="Foreign 2")

    response = await client.get("/api/v1/templates")
    assert response.status_code == 200
    body = response.json()
    assert body == [], f"Expected empty list, got {body!r}"


@pytest.mark.asyncio
async def test_list_templates_include_inactive_still_excludes_other_user(
    client: AsyncClient,
    other_user: User,
    make_template: Any,
) -> None:
    """``?include_inactive=true`` does NOT widen the user-scope filter.

    The soft-delete flag and the user-scope filter are independent —
    opting into inactive rows should still keep the query within the
    caller's tenant. A regression here would be the classic "one filter
    disabled silently disables others" bug.
    """

    await make_template(other_user, name="foreign-active", is_active=True)
    await make_template(other_user, name="foreign-inactive", is_active=False)

    response = await client.get(
        "/api/v1/templates",
        params={"include_inactive": "true"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == [], f"Expected empty list, got {body!r}"


@pytest.mark.asyncio
async def test_list_challenges_excludes_other_user_rows(
    client: AsyncClient,
    other_user: User,
    make_challenge: Any,
) -> None:
    """``GET /api/v1/challenges`` returns ``[]`` when only ``other_user`` has rows."""

    await make_challenge(other_user, name="foreign-ch-1")
    await make_challenge(
        other_user,
        name="foreign-ch-2",
        start_date=date.today() + timedelta(days=7),
    )

    response = await client.get("/api/v1/challenges")
    assert response.status_code == 200
    body = response.json()
    assert body == [], f"Expected empty list, got {body!r}"


# ---------------------------------------------------------------------------
# Response-shape guardrail — ``user_id`` MUST NOT appear on the wire
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shape_post_template(client: AsyncClient) -> None:
    """``POST /api/v1/templates`` 201 body MUST NOT leak ``user_id``."""

    template = await _create_seeded_template(client)
    _assert_no_user_id(template)


@pytest.mark.asyncio
async def test_shape_list_templates(client: AsyncClient) -> None:
    """``GET /api/v1/templates`` list MUST NOT leak ``user_id`` on any row."""

    await _create_seeded_template(client)
    await _create_seeded_template(client)

    response = await client.get("/api/v1/templates")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list) and len(body) >= 2
    _assert_no_user_id(body)


@pytest.mark.asyncio
async def test_shape_get_template_with_nested_items(client: AsyncClient) -> None:
    """``GET /templates/{id}`` MUST NOT leak ``user_id`` — including inside ``items[]``.

    The recursive walker means we catch a regression even if a future
    schema change embeds ``user_id`` inside a nested item dict (the
    exact thing the ``TemplateItemRead`` schema was designed to prevent).
    """

    template = await _create_seeded_template(client)
    # Seed a couple of items so the ``items`` array is non-empty and
    # the recursive walker has something to descend into.
    await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={"label": "alpha", "type": "checkbox"},
    )
    await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={"label": "beta", "type": "text"},
    )

    response = await client.get(f"/api/v1/templates/{template['id']}")
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    _assert_no_user_id(body)


@pytest.mark.asyncio
async def test_shape_patch_template(client: AsyncClient) -> None:
    """``PATCH /templates/{id}`` body MUST NOT leak ``user_id``."""

    template = await _create_seeded_template(client)
    response = await client.patch(
        f"/api/v1/templates/{template['id']}",
        json={"title": "renamed"},
    )
    assert response.status_code == 200
    _assert_no_user_id(response.json())


@pytest.mark.asyncio
async def test_shape_post_template_item(client: AsyncClient) -> None:
    """``POST /templates/{id}/items`` 201 body MUST NOT leak ``user_id``."""

    template = await _create_seeded_template(client)
    response = await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={"label": "x", "type": "checkbox"},
    )
    assert response.status_code == 201
    _assert_no_user_id(response.json())


@pytest.mark.asyncio
async def test_shape_patch_template_item(client: AsyncClient) -> None:
    """``PATCH /templates/{id}/items/{item_id}`` body MUST NOT leak ``user_id``."""

    template = await _create_seeded_template(client)
    create_resp = await client.post(
        f"/api/v1/templates/{template['id']}/items",
        json={"label": "orig", "type": "checkbox"},
    )
    assert create_resp.status_code == 201
    item = create_resp.json()

    response = await client.patch(
        f"/api/v1/templates/{template['id']}/items/{item['id']}",
        json={"label": "new"},
    )
    assert response.status_code == 200
    _assert_no_user_id(response.json())


@pytest.mark.asyncio
async def test_shape_reorder_template_items(client: AsyncClient) -> None:
    """``POST /templates/{id}/items/reorder`` list body MUST NOT leak ``user_id``."""

    template = await _create_seeded_template(client)
    a = (
        await client.post(
            f"/api/v1/templates/{template['id']}/items",
            json={"label": "a", "type": "checkbox"},
        )
    ).json()
    b = (
        await client.post(
            f"/api/v1/templates/{template['id']}/items",
            json={"label": "b", "type": "checkbox"},
        )
    ).json()

    # Swap positions — the payload covers every item, satisfying the
    # "full reorder" rule (ADR-012).
    response = await client.post(
        f"/api/v1/templates/{template['id']}/items/reorder",
        json={
            "items": [
                {"id": a["id"], "position_index": 1},
                {"id": b["id"], "position_index": 0},
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list) and len(body) == 2
    _assert_no_user_id(body)


@pytest.mark.asyncio
async def test_shape_post_challenge(client: AsyncClient) -> None:
    """``POST /api/v1/challenges`` 201 body MUST NOT leak ``user_id``."""

    challenge = await _create_seeded_challenge(client)
    _assert_no_user_id(challenge)


@pytest.mark.asyncio
async def test_shape_get_challenge(client: AsyncClient) -> None:
    """``GET /api/v1/challenges/{id}`` body MUST NOT leak ``user_id``."""

    created = await _create_seeded_challenge(client, name="get-me")
    response = await client.get(f"/api/v1/challenges/{created['id']}")
    assert response.status_code == 200
    _assert_no_user_id(response.json())


@pytest.mark.asyncio
async def test_shape_list_challenges(client: AsyncClient) -> None:
    """``GET /api/v1/challenges`` list MUST NOT leak ``user_id`` on any row."""

    await _create_seeded_challenge(client, name="list-a", start_date="2026-02-01")
    await _create_seeded_challenge(client, name="list-b", start_date="2026-03-01")

    response = await client.get("/api/v1/challenges")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list) and len(body) >= 2
    _assert_no_user_id(body)


@pytest.mark.asyncio
async def test_shape_patch_challenge(client: AsyncClient) -> None:
    """``PATCH /api/v1/challenges/{id}`` body MUST NOT leak ``user_id``."""

    created = await _create_seeded_challenge(client, name="patch-me")
    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"name": "renamed"},
    )
    assert response.status_code == 200
    _assert_no_user_id(response.json())
