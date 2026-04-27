"""Smoke tests pinning the shape of ``GET /openapi.json``.

FastAPI auto-generates ``/openapi.json`` from the routers mounted on
the app. That document is the wire contract the frontend, any future
SDK generator, and the Swagger UI all consume — so a regression on its
shape (a missing route, a leaked internal field, a dropped tag)
silently breaks downstream tooling long before any endpoint test
notices.

These tests do NOT validate the OpenAPI document against the JSON
Schema meta-spec — that's FastAPI's responsibility. They pin the
**project-specific invariants** that matter for Daymark:

* Every M2 route is present at the canonical URL with the canonical
  methods (no accidentally-unmounted route, no typo in a prefix).
* No endpoint leaks ``user_id`` in its request or response schema —
  ``user_id`` is implied by auth context and MUST NOT appear on the
  wire (security + existence-non-leak rule).
* Every operation has a tag from the approved set so the generated
  docs are navigable — an un-tagged operation falls into the "default"
  bucket in Swagger UI which is a UX regression.

Running these against the real app (via the ``client`` fixture) means
they fire on the same startup path every endpoint test uses; if a
future feature mounts a misnamed router or forgets to strip
``user_id`` from a new response schema, the offending PR fails in CI.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

_M2_ROUTES: list[tuple[str, set[str]]] = [
    ("/api/v1/health", {"get"}),
    ("/api/v1/me", {"get"}),
    ("/api/v1/templates", {"get", "post"}),
    ("/api/v1/templates/{template_id}", {"get", "patch", "delete"}),
    ("/api/v1/templates/{template_id}/items", {"post"}),
    ("/api/v1/templates/{template_id}/items/{item_id}", {"patch", "delete"}),
    ("/api/v1/templates/{template_id}/items/reorder", {"post"}),
    ("/api/v1/challenges", {"get", "post"}),
    ("/api/v1/challenges/{challenge_id}", {"get", "patch", "delete"}),
    # M4 — pages domain. Listed here rather than in a second list so
    # the shared missing-paths / missing-methods audit below keeps
    # working as a single pass; tests still read "M2" in names for
    # historical continuity, but the canonical-routes invariant covers
    # everything mounted on the app.
    ("/api/v1/challenges/{challenge_id}/pages", {"get", "post"}),
    ("/api/v1/pages/{page_id}", {"get", "delete"}),
    ("/api/v1/pages/{page_id}/items/{template_item_id}", {"put"}),
    # M5 — PDF render + download. Both live under the shared ``pages``
    # tag (no new tag) so Swagger groups them with the CRUD routes.
    ("/api/v1/pages/{page_id}/render", {"post"}),
    ("/api/v1/pages/{page_id}/pdf", {"get"}),
    # M7 — scans domain. Three endpoints under the new ``scans`` tag:
    # multipart upload (POST), polling (GET), user-confirm (PATCH).
    ("/api/v1/scans", {"post"}),
    ("/api/v1/scans/{scan_id}", {"get"}),
    ("/api/v1/scans/{scan_id}/confirm", {"patch"}),
    # M10 — landing domain. Single GET endpoint under the ``landing``
    # tag that aggregates the user's profile, global stats,
    # per-challenge cards, and calendar heatmap into one response.
    ("/api/v1/landing", {"get"}),
]
"""Canonical (path, {methods}) pairs for every route M2 ships.

Listed explicitly rather than introspected from the FastAPI router
tree so the test fails loudly when a route is accidentally removed,
renamed, or has its method set narrowed. Keeping this list small and
flat makes failures obvious: the diff names the missing path.
"""

_ALLOWED_TAGS: set[str] = {"v1", "templates", "challenges", "pages", "scans", "landing"}
"""Tags every operation MUST declare at least one of.

``v1`` covers the health + me endpoints mounted directly on the
versioned router; ``templates`` and ``challenges`` come from the two
domain routers. Adding a new domain means adding its tag here
deliberately so this test doubles as a reminder to pick a stable tag.
"""

_HTTP_OPS: set[str] = {"get", "post", "put", "patch", "delete"}
"""Set of HTTP method keys to inspect inside each path entry.

OpenAPI path items also carry keys like ``parameters`` and ``summary``
that are NOT operations; iterating only over this set keeps operation
scans from misinterpreting metadata as an operation.
"""


@pytest.mark.asyncio
async def test_openapi_json_is_reachable(client: AsyncClient) -> None:
    """``GET /openapi.json`` returns 200 and parses as a JSON object.

    FastAPI mounts this endpoint automatically, so failing this test
    means something broke at the framework wiring layer (the lifespan
    crashed, a router raised at import, etc.). It's the cheapest
    possible smoke test and serves as a prerequisite for the more
    targeted schema assertions below.
    """

    response = await client.get("/openapi.json")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)
    assert "paths" in body


@pytest.mark.asyncio
async def test_openapi_contains_all_m2_routes(client: AsyncClient) -> None:
    """Every M2 route appears at the canonical URL with the canonical methods.

    Iterates :data:`_M2_ROUTES` and asserts that the OpenAPI document
    has each path mounted and that the declared HTTP methods are a
    superset of what the change shipped. We use a subset check
    (``expected <= present``) rather than equality so future additions
    (e.g. adding HEAD support) do not spuriously break this test; the
    guardrail is "the route exists with at least these methods",
    which is what downstream clients actually depend on.
    """

    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]

    missing_paths: list[str] = []
    missing_methods: list[str] = []
    for path, methods in _M2_ROUTES:
        if path not in paths:
            missing_paths.append(path)
            continue
        present = {m for m in paths[path].keys() if m in _HTTP_OPS}
        gap = methods - present
        if gap:
            missing_methods.append(f"{path}: missing {sorted(gap)}")

    assert not missing_paths, f"OpenAPI is missing paths: {missing_paths}"
    assert not missing_methods, f"OpenAPI has paths with missing methods: {missing_methods}"


@pytest.mark.asyncio
async def test_openapi_no_endpoint_leaks_user_id(client: AsyncClient) -> None:
    """No request or response schema exposes a ``user_id`` field.

    Walks every schema under ``components.schemas`` recursively looking
    for a property named ``user_id``. The invariant comes straight
    from the spec: ``user_id`` is derived from the auth dependency and
    MUST NOT appear on the wire — neither as a required request field
    (callers can't forge ownership) nor as a response field (there's
    nothing useful to return since v1 is single-user and any client
    seeing a ``user_id`` would start building assumptions around
    multi-user semantics we don't ship yet).

    We scan ``components.schemas`` rather than each operation's
    inlined payload because FastAPI materializes every Pydantic model
    into that namespace and every operation references it by ``$ref`` —
    so this one pass catches every request body and every response
    across every route. Nested ``items`` arrays (``TemplateRead.items``
    carries a list of ``TemplateItemRead``) are reachable because the
    walker recurses into ``properties`` and ``items``.
    """

    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()

    schemas: dict[str, Any] = spec.get("components", {}).get("schemas", {})
    offenders: list[str] = []

    for schema_name, schema in schemas.items():
        if _schema_has_user_id(schema):
            offenders.append(schema_name)

    assert not offenders, (
        f"The following response/request schemas leak 'user_id' on the wire: {offenders}. "
        "user_id is derived from auth and must never appear in any OpenAPI schema."
    )


@pytest.mark.asyncio
async def test_openapi_tags_are_consistent(client: AsyncClient) -> None:
    """Every operation declares at least one tag from the approved set.

    Iterates every path item's operations and verifies their
    ``tags`` list intersects :data:`_ALLOWED_TAGS`. An operation with
    no tags lands in Swagger UI's anonymous "default" section, which
    makes the generated docs ugly and is almost always a sign that a
    router forgot its ``tags=`` argument. Restricting to an approved
    set also forces a conscious "do I really want a new tag?"
    conversation the first time a new domain ships — if you see this
    test fail because of a new tag, the fix is to update
    :data:`_ALLOWED_TAGS` alongside the router.
    """

    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()

    untagged: list[str] = []
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method not in _HTTP_OPS:
                continue
            tags = set(operation.get("tags", []))
            if not tags & _ALLOWED_TAGS:
                untagged.append(f"{method.upper()} {path} tags={sorted(tags)}")

    assert not untagged, (
        "The following operations have no tag from the approved set "
        f"{sorted(_ALLOWED_TAGS)}: {untagged}"
    )


def _schema_has_user_id(schema: Any) -> bool:
    """Return ``True`` when ``schema`` — or any nested sub-schema — declares ``user_id``.

    Recurses through the common OpenAPI schema composition keys
    (``properties``, ``items``, ``allOf``, ``anyOf``, ``oneOf``) so
    that a ``user_id`` buried inside, say, ``TemplateRead.items[0]``
    (the nested ``TemplateItemRead`` list) would still be caught.
    ``$ref`` entries are NOT followed because every referenced schema
    is itself a top-level entry in ``components.schemas`` and will be
    scanned independently by the caller — recursing through refs
    would either require carrying the full spec dict through the
    recursion or build an infinite loop on self-referential schemas,
    neither of which buys us anything the flat pass doesn't already
    provide.

    Parameters:
        schema: An OpenAPI schema fragment (dict) or a value inside
            one. Non-dict values short-circuit to ``False``.

    Returns:
        ``True`` when the fragment declares or nests a ``user_id``
        property; ``False`` otherwise.
    """

    if not isinstance(schema, dict):
        return False

    properties = schema.get("properties")
    if isinstance(properties, dict) and "user_id" in properties:
        return True

    if isinstance(properties, dict):
        for prop_schema in properties.values():
            if _schema_has_user_id(prop_schema):
                return True

    items = schema.get("items")
    if isinstance(items, dict) and _schema_has_user_id(items):
        return True

    for composition_key in ("allOf", "anyOf", "oneOf"):
        members = schema.get(composition_key)
        if isinstance(members, list):
            for member in members:
                if _schema_has_user_id(member):
                    return True

    return False
