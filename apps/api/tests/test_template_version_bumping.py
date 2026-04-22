"""Targeted tests for ADR-010 — template ``version`` bumping.

The CRUD suite (``test_templates_crud.py``) covers the happy-path shape
contracts. This file focuses exclusively on the **version-bump rule**:
which PATCHes increment ``version`` and which leave it alone. Each
scenario is a single small test so a regression immediately localizes
to the field it broke on.

ADR-010 rule (locked):

* ``layout_config``, ``paper_size``, ``language`` → bump version.
* Everything else (``name``, ``title``, ``subtitle``, ``is_active``) →
  do not bump.
* Multiple layout-affecting fields in one PATCH → bump once, not once
  per field. The semantic is "this HTTP request produced one new
  printable layout", not "this request touched N fields".
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient


async def _create_template(client: AsyncClient, **overrides: object) -> dict[str, object]:
    """Create a template via POST and return the parsed JSON body."""

    payload: dict[str, object] = {
        "name": "bump-seed",
        "title": "Bump Seed",
        **overrides,
    }
    response = await client.post("/api/v1/templates", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _patch_template(
    client: AsyncClient,
    template_id: str,
    body: dict[str, object],
) -> dict[str, object]:
    """PATCH the template and return the parsed JSON body."""

    response = await client.patch(f"/api/v1/templates/{template_id}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_patch_name_does_not_bump_version(client: AsyncClient) -> None:
    """PATCH on ``name`` alone leaves ``version`` unchanged."""

    created = await _create_template(client)
    assert created["version"] == 1

    updated = await _patch_template(client, str(created["id"]), {"name": "renamed"})

    assert updated["version"] == 1
    assert updated["name"] == "renamed"


@pytest.mark.asyncio
async def test_patch_layout_config_bumps_version(client: AsyncClient) -> None:
    """PATCH on ``layout_config`` increments ``version`` by exactly 1."""

    created = await _create_template(client, layout_config={"margin_mm": 10})
    assert created["version"] == 1

    updated = await _patch_template(
        client,
        str(created["id"]),
        {"layout_config": {"margin_mm": 12}},
    )

    assert updated["version"] == 2
    assert updated["layout_config"] == {"margin_mm": 12}


@pytest.mark.asyncio
async def test_patch_paper_size_bumps_version(client: AsyncClient) -> None:
    """Switching ``paper_size`` bumps ``version``."""

    created = await _create_template(client)
    assert created["paper_size"] == "A4"
    assert created["version"] == 1

    updated = await _patch_template(
        client,
        str(created["id"]),
        {"paper_size": "Letter"},
    )

    assert updated["version"] == 2
    assert updated["paper_size"] == "Letter"


@pytest.mark.asyncio
async def test_patch_language_bumps_version(client: AsyncClient) -> None:
    """Changing ``language`` bumps ``version`` (label strings are part of the layout)."""

    created = await _create_template(client)
    assert created["language"] == "es"
    assert created["version"] == 1

    updated = await _patch_template(
        client,
        str(created["id"]),
        {"language": "en"},
    )

    assert updated["version"] == 2
    assert updated["language"] == "en"


@pytest.mark.asyncio
async def test_patch_subtitle_does_not_bump_version(client: AsyncClient) -> None:
    """Subtitle is metadata, not layout — must NOT bump version."""

    created = await _create_template(client, subtitle="first")
    assert created["version"] == 1

    updated = await _patch_template(
        client,
        str(created["id"]),
        {"subtitle": "second"},
    )

    assert updated["version"] == 1
    assert updated["subtitle"] == "second"


@pytest.mark.asyncio
async def test_patch_is_active_does_not_bump_version(client: AsyncClient) -> None:
    """Toggling the soft-delete flag does not change the printable layout.

    The DB row snapshotted by ``page_instances.template_version`` is the
    same whether ``is_active`` is true or false — only the visibility
    of the template in the editor changes. Bumping ``version`` here
    would force a new layout snapshot for a non-change.
    """

    created = await _create_template(client)
    assert created["version"] == 1
    assert created["is_active"] is True

    deactivated = await _patch_template(
        client,
        str(created["id"]),
        {"is_active": False},
    )
    assert deactivated["version"] == 1
    assert deactivated["is_active"] is False

    reactivated = await _patch_template(
        client,
        str(created["id"]),
        {"is_active": True},
    )
    assert reactivated["version"] == 1
    assert reactivated["is_active"] is True


@pytest.mark.asyncio
async def test_patch_multiple_layout_fields_bumps_once(client: AsyncClient) -> None:
    """Two layout-affecting fields in one PATCH still bumps ``version`` by exactly 1.

    Per ADR-010, the rule is "one request → at most one new layout
    version", not "one field → one bump". A caller that changes
    ``layout_config`` AND ``paper_size`` in a single call sees
    ``version`` go from N to N+1, not N+2.
    """

    created = await _create_template(client, layout_config={"margin_mm": 10})
    assert created["version"] == 1

    updated = await _patch_template(
        client,
        str(created["id"]),
        {
            "layout_config": {"margin_mm": 15},
            "paper_size": "Letter",
        },
    )

    assert updated["version"] == 2
    assert updated["layout_config"] == {"margin_mm": 15}
    assert updated["paper_size"] == "Letter"
