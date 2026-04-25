"""Integration tests for ROI emission on POST /pages/{id}/render (M7).

Covers spec ``roi-emission-{a,b,c}``:

* Spec roi-emission-a: ``compute_roi_map`` emits boolean-only bbox
  entries (verified via the persisted ``template_items.roi_config``
  JSONB after a successful render).
* Spec roi-emission-b: the API persists ROI in the SAME transaction
  as ``pdf_file_path`` / ``rendered_at`` / ``qr_payload``, and a
  re-render overwrites prior values.
* Spec roi-emission-c: render failure leaves NO ROI write (atomic
  failure — ADR-027 invariant extended to roi_config).

These tests use the same monkeypatched-renderer pattern as
``test_pages_render`` so the suite stays under the 15s wall-time
budget. We exercise the real ``compute_roi_map`` function (it's pure
and fast — no point mocking it).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.template_item import TemplateItem


# ---------------------------------------------------------------------------
# Helpers (mirror test_pages_render.py)
# ---------------------------------------------------------------------------


_STUB_PDF_BYTES = b"%PDF-1.4\n%stub\n" + b"x" * 2048


async def _create_template(client: AsyncClient, *, name: str = "tpl") -> dict[str, Any]:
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
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={"label": label, "type": item_type},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(client: AsyncClient) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/challenges",
        json={"name": "ch", "total_days": 30, "start_date": "2026-01-01"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_page(
    client: AsyncClient,
    challenge_id: str,
    template_id: str,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/challenges/{challenge_id}/pages",
        json={
            "template_id": template_id,
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Lunes 01 de Enero",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def pdf_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "pdfs"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("daymark_api.routers.pages.PDF_ROOT", root)
    return root


@pytest.fixture
def mock_render(
    monkeypatch: pytest.MonkeyPatch,
    pdf_root: Path,
) -> dict[str, Any]:
    """Stub the renderer — ROI emission still runs against the real fn."""

    calls: list[dict[str, Any]] = []

    def _stub(*, page_id: Any, pdf_root: Path, **ctx: Any) -> Path:
        pdf_root.mkdir(parents=True, exist_ok=True)
        final = pdf_root / f"{page_id}.pdf"
        final.write_bytes(_STUB_PDF_BYTES)
        calls.append({"page_id": page_id, "pdf_root": pdf_root, **ctx})
        return final

    monkeypatch.setattr("daymark_api.routers.pages.render_page_to_path", _stub)
    return {"calls": calls, "pdf_root": pdf_root}


# ---------------------------------------------------------------------------
# Spec roi-emission-a/b — happy path persistence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_persists_roi_for_boolean_items_only(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_render: dict[str, Any],
) -> None:
    """Spec roi-emission-a + roi-emission-b: each boolean item gets a bbox.

    Mixed template (1 checkbox + 1 text + 1 number); only the checkbox
    row's roi_config picks up ``{x, y, w, h}``. Text + number stay at
    the default ``{}``.
    """

    tpl = await _create_template(client)
    box = await _create_template_item(
        client, tpl["id"], label="Agua 2L", item_type="checkbox"
    )
    txt = await _create_template_item(
        client, tpl["id"], label="Notas", item_type="text"
    )
    num = await _create_template_item(
        client, tpl["id"], label="Pasos", item_type="number"
    )
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert response.status_code == 200, response.text

    # Pull each TemplateItem fresh from the DB to inspect roi_config.
    box_item = (
        await db_session.execute(
            select(TemplateItem).where(TemplateItem.id == UUID(box["id"]))
        )
    ).scalar_one()
    txt_item = (
        await db_session.execute(
            select(TemplateItem).where(TemplateItem.id == UUID(txt["id"]))
        )
    ).scalar_one()
    num_item = (
        await db_session.execute(
            select(TemplateItem).where(TemplateItem.id == UUID(num["id"]))
        )
    ).scalar_one()

    # Boolean item: bbox keys present + values in (0, 1).
    assert set(box_item.roi_config.keys()) == {"x", "y", "w", "h"}
    for v in box_item.roi_config.values():
        assert 0.0 < v < 1.0

    # text + number: untouched (default {} from migration).
    assert txt_item.roi_config == {}
    assert num_item.roi_config == {}


@pytest.mark.asyncio
async def test_re_render_overwrites_existing_roi(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_render: dict[str, Any],
) -> None:
    """Spec roi-emission-b: re-render overwrites prior roi_config payload.

    Last-write-wins (ADR-041). Two consecutive POST /render calls
    produce identical ROI maps because the layout is deterministic, but
    the WRITE happens both times — a stale payload from a previous
    render with a different paper_size would otherwise survive.
    """

    tpl = await _create_template(client)
    box = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    # First render
    first = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert first.status_code == 200

    box_item = (
        await db_session.execute(
            select(TemplateItem).where(TemplateItem.id == UUID(box["id"]))
        )
    ).scalar_one()
    first_bbox = dict(box_item.roi_config)
    assert set(first_bbox.keys()) == {"x", "y", "w", "h"}

    # Tamper with the persisted bbox to simulate stale data.
    box_item.roi_config = {"x": 9.99, "y": 9.99, "w": 9.99, "h": 9.99}
    await db_session.commit()

    # Second render — should overwrite the tampered payload.
    second = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert second.status_code == 200

    await db_session.refresh(box_item)
    second_bbox = dict(box_item.roi_config)
    assert second_bbox == first_bbox  # Layout is deterministic.
    assert second_bbox != {"x": 9.99, "y": 9.99, "w": 9.99, "h": 9.99}


# ---------------------------------------------------------------------------
# Spec roi-emission-c — render failure → no ROI write
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_failure_does_not_persist_roi(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    pdf_root: Path,
) -> None:
    """Spec roi-emission-c: renderer raising leaves roi_config untouched."""

    def _boom(**_: Any) -> Path:
        raise RuntimeError("weasyprint exploded")

    monkeypatch.setattr("daymark_api.routers.pages.render_page_to_path", _boom)

    tpl = await _create_template(client)
    box = await _create_template_item(client, tpl["id"], item_type="checkbox")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert response.status_code == 500
    assert response.json() == {"detail": "Rendering failed"}

    # roi_config stays at default {} — no partial write.
    box_item = (
        await db_session.execute(
            select(TemplateItem).where(TemplateItem.id == UUID(box["id"]))
        )
    ).scalar_one()
    assert box_item.roi_config == {}
