"""End-to-end tests for the M5 PDF render / download surface.

Covers the four new behaviors shipped in Phase 3:

* ``POST /api/v1/pages/{page_id}/render`` — renders the page to
  ``PDF_ROOT/{page_id}.pdf`` and updates the DB row with
  ``pdf_file_path`` + ``rendered_at``.
* ``GET /api/v1/pages/{page_id}/pdf`` — streams the rendered PDF
  inline with ``Content-Type: application/pdf``.
* ``DELETE /api/v1/pages/{page_id}`` — best-effort unlinks the PDF
  file after the row is committed-gone.

Test strategy (per M5 design `testing-strategy-a` + `-b`):

* The renderer is monkeypatched at the router boundary
  (``daymark_api.routers.pages.render_page_to_path``) for every test
  except the two smoke tests, so the suite's wall time stays inside
  the <15s budget from spec testing-b. The stub writes a fake PDF
  (``b"%PDF-1.4\\n..."`` + filler) to the monkeypatched
  ``PDF_ROOT`` under ``tmp_path`` so tests that assert on disk state
  remain hermetic.
* The two smoke tests exercise the real WeasyPrint stack end-to-end
  (one for POST /render, one for a POST-then-GET round trip) to prove
  the wire shape holds against the real renderer.
* Cross-user assertions build a second user + owned
  (template, challenge, page) row via the fixture factories in
  :mod:`conftest`, then issue the request as the seeded user. The
  seeded user cannot see the other user's page, so every endpoint
  returns 404.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.page_instance import PageInstance
from daymark_api.models.user import User


# ---------------------------------------------------------------------------
# Helpers — mirror test_pages_crud.py so each test reads top-down.
# ---------------------------------------------------------------------------


async def _create_template(
    client: AsyncClient,
    *,
    name: str = "tpl",
) -> dict[str, Any]:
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
) -> dict[str, Any]:
    """POST a template_item nested under ``template_id``."""

    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={"label": label},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(
    client: AsyncClient,
    *,
    total_days: int = 30,
    start_date: str = "2026-01-01",
) -> dict[str, Any]:
    """POST a challenge and return its JSON body."""

    response = await client.post(
        "/api/v1/challenges",
        json={
            "name": "ch",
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
    display_date: str = "Lunes 01 de Enero",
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
# Fixtures
# ---------------------------------------------------------------------------


_STUB_PDF_BYTES = b"%PDF-1.4\n%stub\n" + b"x" * 2048
"""Plausible PDF prefix + filler bytes for tests that mock the renderer.

Starts with the magic bytes so existence checks and
``Content-Type`` assertions are meaningful without running WeasyPrint.
"""


@pytest.fixture
def pdf_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Redirect :data:`PDF_ROOT` to a per-test ``tmp_path`` directory.

    Tests that assert on disk state use this fixture so writes do NOT
    land under ``/app/data/pdfs`` (the shared bind-mount).  The
    directory is created up-front to mirror the lifespan hook's mkdir
    so tests don't need to re-create it.
    """

    root = tmp_path / "pdfs"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("daymark_api.routers.pages.PDF_ROOT", root)
    return root


@pytest.fixture
def mock_render(
    monkeypatch: pytest.MonkeyPatch,
    pdf_root: Path,
) -> dict[str, Any]:
    """Monkeypatch the renderer to write fake PDF bytes synchronously.

    Returns a dict whose ``calls`` key records each invocation — tests
    that need to assert call count / idempotency inspect that list.
    """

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
# POST /render — happy paths + idempotency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_fresh_page_sets_pdf_file_path_and_rendered_at(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """A never-rendered page returns 200 with both columns populated + file on disk."""

    tpl = await _create_template(client)
    await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    assert page["pdf_file_path"] is None
    assert page["rendered_at"] is None

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == page["id"]
    assert body["pdf_file_path"] is not None
    assert body["pdf_file_path"].endswith(f"{page['id']}.pdf")
    assert body["rendered_at"] is not None
    # File is physically on disk under the patched PDF_ROOT.
    expected_file = mock_render["pdf_root"] / f"{page['id']}.pdf"
    assert expected_file.exists()
    assert expected_file.read_bytes().startswith(b"%PDF-")
    # user_id MUST NOT leak.
    assert "user_id" not in body
    # Renderer called exactly once.
    assert len(mock_render["calls"]) == 1


@pytest.mark.asyncio
async def test_render_is_idempotent_and_bumps_rendered_at(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """Re-rendering bumps ``rendered_at`` and overwrites the file in place."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    first = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert first.status_code == 200
    first_body = first.json()
    first_path = first_body["pdf_file_path"]
    first_rendered_at = first_body["rendered_at"]

    # Overwrite the fake file with different bytes so we can prove the
    # second render replaced it.
    (mock_render["pdf_root"] / f"{page['id']}.pdf").write_bytes(b"%PDF-OLD")

    second = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert second.status_code == 200
    second_body = second.json()

    # Same on-disk filename; ``rendered_at`` monotonic.
    assert second_body["pdf_file_path"] == first_path
    assert second_body["rendered_at"] >= first_rendered_at
    # File was overwritten by the second render (stub bytes, not OLD).
    disk_bytes = (mock_render["pdf_root"] / f"{page['id']}.pdf").read_bytes()
    assert disk_bytes.startswith(b"%PDF-1.4")
    assert len(mock_render["calls"]) == 2


@pytest.mark.asyncio
async def test_render_response_preserves_item_results_and_schema(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """The render response body matches :class:`PageInstanceRead`."""

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    # Seed an item_result so the nested array is non-empty.
    await client.put(
        f"/api/v1/pages/{page['id']}/items/{item['id']}",
        json={"value_bool": True},
    )

    response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert response.status_code == 200
    body = response.json()

    # Keys the PageInstanceRead schema pins must all be present.
    for key in (
        "id",
        "challenge_id",
        "template_id",
        "template_version",
        "challenge_day",
        "iso_date",
        "display_date",
        "pdf_file_path",
        "rendered_at",
        "item_results",
        "created_at",
    ):
        assert key in body, f"PageInstanceRead missing {key!r}"
    assert len(body["item_results"]) == 1
    assert body["item_results"][0]["template_item_id"] == item["id"]


# ---------------------------------------------------------------------------
# POST /render — failure paths (never-orphan)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_failure_leaves_row_and_disk_clean(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    pdf_root: Path,
) -> None:
    """Renderer raising returns 500; pdf_file_path + rendered_at stay null; no file on disk."""

    def _boom(**_: Any) -> Path:
        raise RuntimeError("weasyprint exploded")

    monkeypatch.setattr("daymark_api.routers.pages.render_page_to_path", _boom)

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 500
    assert response.json() == {"detail": "Rendering failed"}
    # Row is unchanged — fetch fresh and inspect.
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 200
    refetched = get_response.json()
    assert refetched["pdf_file_path"] is None
    assert refetched["rendered_at"] is None
    # No file under PDF_ROOT for this page.
    assert not (pdf_root / f"{page['id']}.pdf").exists()


@pytest.mark.asyncio
async def test_render_unknown_page_returns_404(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """POSTing /render on a non-existent UUID returns 404 without touching the renderer."""

    response = await client.post(f"/api/v1/pages/{uuid4()}/render")
    assert response.status_code == 404
    assert response.json() == {"detail": "Page not found"}
    # Renderer never called.
    assert mock_render["calls"] == []


@pytest.mark.asyncio
async def test_render_cross_user_page_returns_404(
    client: AsyncClient,
    other_user: User,
    make_template: Any,
    make_challenge: Any,
    make_page_instance: Any,
    db_session: AsyncSession,
    mock_render: dict[str, Any],
) -> None:
    """User B's page is invisible to the seeded user — render returns 404."""

    other_template = await make_template(other_user)
    other_challenge = await make_challenge(other_user)
    other_page = await make_page_instance(
        template=other_template,
        challenge=other_challenge,
    )
    await db_session.commit()

    response = await client.post(f"/api/v1/pages/{other_page.id}/render")
    assert response.status_code == 404
    assert response.json() == {"detail": "Page not found"}
    # Cross-user path must not invoke the renderer either.
    assert mock_render["calls"] == []


# ---------------------------------------------------------------------------
# GET /pdf — happy + 404 matrix
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_pdf_happy_path_streams_application_pdf(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """GET /pdf returns 200 with the right Content-Type and inline Content-Disposition."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    render_response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert render_response.status_code == 200

    response = await client.get(f"/api/v1/pages/{page['id']}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    disposition = response.headers.get("content-disposition", "")
    assert disposition.startswith("inline")
    assert f'filename="{page["id"]}.pdf"' in disposition
    # Body is the exact bytes the mock renderer wrote to disk.
    assert response.content == _STUB_PDF_BYTES


@pytest.mark.asyncio
async def test_get_pdf_before_render_returns_404(
    client: AsyncClient,
) -> None:
    """GET /pdf on a never-rendered page returns 404 (pdf_file_path IS NULL)."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.get(f"/api/v1/pages/{page['id']}/pdf")
    assert response.status_code == 404
    body = response.json()
    assert body["detail"] == "PDF not rendered"


@pytest.mark.asyncio
async def test_get_pdf_when_file_missing_on_disk_auto_rerenders(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """Row says rendered, but file is gone → auto-rerender + serve.

    Self-heals the WSL2 docker-bind-mount-stale gotcha and any other
    case where the disk file disappears (manual delete, volume reset,
    cleanup script). The DB still carries everything we need to
    regenerate the PDF; we re-render on demand and stream it back
    instead of surfacing a 404 the user can't recover from on their
    own.
    """

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    render_response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert render_response.status_code == 200
    assert len(mock_render["calls"]) == 1

    # Nuke the file from disk — simulates manual delete, volume wipe,
    # or a stale bind mount that lost track of the host directory.
    target = mock_render["pdf_root"] / f"{page['id']}.pdf"
    target.unlink()
    assert not target.exists()

    response = await client.get(f"/api/v1/pages/{page['id']}/pdf")
    # Auto-rerender succeeded → 200 with the regenerated PDF stream.
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")

    # The renderer was called a SECOND time — proof of the self-heal.
    assert len(mock_render["calls"]) == 2
    # And the file is back on disk for the next caller.
    assert target.exists()


@pytest.mark.asyncio
async def test_get_pdf_unknown_page_returns_404(client: AsyncClient) -> None:
    """GET /pdf on an unknown UUID returns 404."""

    response = await client.get(f"/api/v1/pages/{uuid4()}/pdf")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_pdf_cross_user_returns_404(
    client: AsyncClient,
    other_user: User,
    make_template: Any,
    make_challenge: Any,
    make_page_instance: Any,
    db_session: AsyncSession,
    pdf_root: Path,
) -> None:
    """User B's rendered PDF is invisible to the seeded user — GET returns 404 and no bytes leak."""

    other_template = await make_template(other_user)
    other_challenge = await make_challenge(other_user)
    other_page = await make_page_instance(
        template=other_template,
        challenge=other_challenge,
        pdf_file_path=f"/app/data/pdfs/{uuid4()}.pdf",  # cosmetic; handler ignores this
    )
    await db_session.commit()

    # Plant a file at the canonical location to prove that even with
    # the file present on disk, scoping 404 wins over the stream.
    (pdf_root / f"{other_page.id}.pdf").write_bytes(_STUB_PDF_BYTES)

    response = await client.get(f"/api/v1/pages/{other_page.id}/pdf")
    assert response.status_code == 404
    # Response body is JSON error, not PDF bytes.
    assert response.headers["content-type"].startswith("application/json")
    assert _STUB_PDF_BYTES not in response.content


# ---------------------------------------------------------------------------
# DELETE /pages/{id} — PDF cleanup hook
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_rendered_page_unlinks_pdf_and_returns_204(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """DELETE after render removes both the row and the file on disk."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    render_response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert render_response.status_code == 200
    file_path = mock_render["pdf_root"] / f"{page['id']}.pdf"
    assert file_path.exists()

    delete_response = await client.delete(f"/api/v1/pages/{page['id']}")
    assert delete_response.status_code == 204

    # Row is gone.
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 404
    # File is unlinked.
    assert not file_path.exists()


@pytest.mark.asyncio
async def test_delete_never_rendered_page_still_returns_204(
    client: AsyncClient,
    pdf_root: Path,
) -> None:
    """DELETE on a page that was never rendered skips the unlink cleanly."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    delete_response = await client.delete(f"/api/v1/pages/{page['id']}")
    assert delete_response.status_code == 204
    # No PDF ever existed under PDF_ROOT.
    assert not (pdf_root / f"{page['id']}.pdf").exists()


@pytest.mark.asyncio
async def test_delete_swallows_unlink_failures(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    mock_render: dict[str, Any],
) -> None:
    """A filesystem failure during unlink must NOT propagate — DELETE still returns 204."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    render_response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert render_response.status_code == 200

    # Force Path.unlink to blow up so we exercise the except branch.
    original_unlink = Path.unlink

    def _boom(self: Path, *args: Any, **kwargs: Any) -> None:
        raise OSError("simulated unlink failure")

    monkeypatch.setattr(Path, "unlink", _boom)

    try:
        delete_response = await client.delete(f"/api/v1/pages/{page['id']}")
        assert delete_response.status_code == 204
    finally:
        monkeypatch.setattr(Path, "unlink", original_unlink)

    # Row is gone regardless of the unlink outcome.
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 404


# ---------------------------------------------------------------------------
# POST /render — QR payload persistence (M6 / ADR-032)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_populates_qr_payload(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """Fresh render → response + DB row carry the deterministic v1 QR payload."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=7,
    )

    assert page["qr_payload"] is None

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    body = response.json()

    # Wire response carries the exact v1 schema per ADR-030.
    assert body["qr_payload"] == {
        "v": 1,
        "pid": page["id"],
        "cd": 7,
    }
    # DB row also has the payload (not only the wire body).
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 200
    assert get_response.json()["qr_payload"] == {
        "v": 1,
        "pid": page["id"],
        "cd": 7,
    }
    # Renderer was called with the data URI threaded through
    # build_context — proves ADR-032 wiring.
    assert len(mock_render["calls"]) == 1
    call = mock_render["calls"][0]
    assert "qr_data_uri" in call
    assert isinstance(call["qr_data_uri"], str)
    assert call["qr_data_uri"].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_rerender_overwrites_qr_payload_deterministically(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """Re-render emits the same qr_payload bytes (deterministic) but bumps rendered_at."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=3,
    )

    first = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert first.status_code == 200
    first_body = first.json()
    first_payload = first_body["qr_payload"]
    first_rendered_at = first_body["rendered_at"]

    second = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert second.status_code == 200
    second_body = second.json()

    # Same page_id + same challenge_day → byte-equal payload (ADR-030
    # determinism).
    assert second_body["qr_payload"] == first_payload
    assert second_body["qr_payload"] == {
        "v": 1,
        "pid": page["id"],
        "cd": 3,
    }
    # But rendered_at is re-stamped.
    assert second_body["rendered_at"] >= first_rendered_at
    # Renderer invoked twice, both with the same data URI.
    assert len(mock_render["calls"]) == 2
    assert (
        mock_render["calls"][0]["qr_data_uri"]
        == mock_render["calls"][1]["qr_data_uri"]
    )


@pytest.mark.asyncio
async def test_render_failure_preserves_prior_qr_payload(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    mock_render: dict[str, Any],
) -> None:
    """If render raises AFTER a successful prior render, qr_payload stays at prior value."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=5,
    )

    # First render — populates qr_payload.
    first = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert first.status_code == 200
    original_payload = first.json()["qr_payload"]
    assert original_payload == {
        "v": 1,
        "pid": page["id"],
        "cd": 5,
    }

    # Swap the renderer for a boom — mocking at the router usage site
    # per spec #479 (testing-strategy). Mocking the source module
    # (daymark_pdf_engine.io) would miss the router's local binding.
    def _boom(**_: Any) -> Path:
        raise RuntimeError("weasyprint exploded mid-rerender")

    monkeypatch.setattr(
        "daymark_api.routers.pages.render_page_to_path",
        _boom,
    )

    second = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert second.status_code == 500
    assert second.json() == {"detail": "Rendering failed"}

    # DB row still carries the ORIGINAL payload — no mutation on
    # failure (risk #4 from design render-orchestration).
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 200
    refetched = get_response.json()
    assert refetched["qr_payload"] == original_payload


@pytest.mark.asyncio
async def test_render_failure_on_never_rendered_leaves_qr_payload_null(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    pdf_root: Path,
) -> None:
    """Render failure on a fresh page leaves qr_payload = null in the DB."""

    def _boom(**_: Any) -> Path:
        raise RuntimeError("weasyprint exploded")

    monkeypatch.setattr(
        "daymark_api.routers.pages.render_page_to_path",
        _boom,
    )

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    assert page["qr_payload"] is None

    response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert response.status_code == 500
    assert response.json() == {"detail": "Rendering failed"}

    # qr_payload stays null — nothing was committed, no dirty state
    # on the session (we assign page.qr_payload AFTER render succeeds).
    get_response = await client.get(f"/api/v1/pages/{page['id']}")
    assert get_response.status_code == 200
    refetched = get_response.json()
    assert refetched["qr_payload"] is None
    assert refetched["pdf_file_path"] is None
    assert refetched["rendered_at"] is None


# ---------------------------------------------------------------------------
# Smoke tests — real WeasyPrint (≤2 per spec testing-b)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_smoke_render_produces_real_pdf_bytes(
    client: AsyncClient,
    pdf_root: Path,
) -> None:
    """End-to-end: real WeasyPrint renders a valid PDF starting with ``%PDF-``."""

    tpl = await _create_template(client)
    await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    on_disk = pdf_root / f"{page['id']}.pdf"
    assert on_disk.exists()
    head = on_disk.read_bytes()[:8]
    assert head.startswith(b"%PDF-")
    assert on_disk.stat().st_size > 1024


@pytest.mark.asyncio
async def test_smoke_render_then_download_round_trip(
    client: AsyncClient,
    pdf_root: Path,
) -> None:
    """POST /render followed by GET /pdf returns real PDF bytes via the router."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    render_response = await client.post(f"/api/v1/pages/{page['id']}/render")
    assert render_response.status_code == 200

    download_response = await client.get(f"/api/v1/pages/{page['id']}/pdf")

    assert download_response.status_code == 200
    assert download_response.headers["content-type"] == "application/pdf"
    assert download_response.content.startswith(b"%PDF-")
    assert len(download_response.content) > 1024


# ---------------------------------------------------------------------------
# POST /render — pdf_variant body override (Phase 4 picker rework)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_with_body_variant_uses_override_and_persists(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """POST with ``{"pdf_variant": "corporate"}`` renders with that variant
    AND writes it back onto the template row so the next render remembers
    the choice.
    """

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    # Sanity: fresh templates start at 'default'.
    assert tpl["pdf_variant"] == "default"

    response = await client.post(
        f"/api/v1/pages/{page['id']}/render",
        json={"pdf_variant": "corporate"},
    )

    assert response.status_code == 200, response.text
    # Renderer was called with variant=corporate (the picker override).
    assert len(mock_render["calls"]) == 1
    assert mock_render["calls"][0]["variant"] == "corporate"

    # Template row was updated to remember the choice — the picker
    # opens highlighted on this variant next time the user renders.
    tpl_response = await client.get(f"/api/v1/templates/{tpl['id']}")
    assert tpl_response.status_code == 200
    assert tpl_response.json()["pdf_variant"] == "corporate"


@pytest.mark.asyncio
async def test_render_without_body_falls_back_to_template_variant(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """POSTing /render with NO body uses the template's persisted variant
    (legacy behavior). This is what existing M5 callers do — must keep
    working after the picker rework.
    """

    tpl = await _create_template(client)
    # Bump the template to elegant so the fallback isn't trivially 'default'.
    patch = await client.patch(
        f"/api/v1/templates/{tpl['id']}",
        json={"pdf_variant": "elegant"},
    )
    assert patch.status_code == 200, patch.text
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    # Renderer received the template's persisted variant — the body
    # default_factory(PageRenderRequest) made body.pdf_variant=None,
    # which falls through to template.pdf_variant.
    assert len(mock_render["calls"]) == 1
    assert mock_render["calls"][0]["variant"] == "elegant"

    # Template variant unchanged (no override → no write-back).
    tpl_response = await client.get(f"/api/v1/templates/{tpl['id']}")
    assert tpl_response.json()["pdf_variant"] == "elegant"


@pytest.mark.asyncio
async def test_render_invalid_variant_returns_422(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """An out-of-set variant on the body returns 422 without touching the renderer."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])

    response = await client.post(
        f"/api/v1/pages/{page['id']}/render",
        json={"pdf_variant": "neon"},
    )

    assert response.status_code == 422
    # Renderer was never called — schema validation rejected the payload.
    assert mock_render["calls"] == []


# ---------------------------------------------------------------------------
# POST /render — per-item weekdays_mask filter (post-M10 follow-up)
# ---------------------------------------------------------------------------
#
# The render endpoint must filter ``template.items`` by the page's
# weekday before threading the list into ``RenderItem``. The bit
# convention is bit 0 = Monday … bit 6 = Sunday — same as Python's
# ``datetime.date.weekday()`` so a single ``1 << page.iso_date.weekday()``
# produces the AND-test bit. Items with the legacy default ``127``
# (all bits set) match every weekday, preserving existing behavior.


def _patch_template_item_mask(
    db_session: Any,
    *,
    item_id: str,
    mask: int,
) -> Any:
    """Helper: update ``template_items.weekdays_mask`` via raw SQL.

    The Pydantic ``TemplateItemUpdate`` schema accepts the field, but
    the existing /api/v1/templates/{id}/items endpoints PATCH path
    is fully covered by ``test_template_items_crud.py``. These render
    tests write the mask via SQL UPDATE so they stay focused on the
    render filter behavior — the wire-level contract is exercised
    elsewhere.
    """

    from sqlalchemy import text as _sql_text

    return db_session.execute(
        _sql_text(
            "UPDATE template_items SET weekdays_mask = :m WHERE id = :i"
        ),
        {"m": mask, "i": item_id},
    )


@pytest.mark.asyncio
async def test_render_filters_items_by_weekday(
    client: AsyncClient,
    mock_render: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Items whose ``weekdays_mask`` excludes the page's weekday are dropped.

    Seed three items on a template with masks targeting different
    days: Mon-only (1), Wed-only (4), all-days (127). Render a page
    whose ``iso_date`` is a Monday — only the Mon-only and the all-days
    items should land in the renderer's ``items`` list.
    """

    tpl = await _create_template(client)
    item_mon = await _create_template_item(client, tpl["id"], label="Mon-only")
    item_wed = await _create_template_item(client, tpl["id"], label="Wed-only")
    item_all = await _create_template_item(client, tpl["id"], label="All-days")

    # Bit 0 (Monday) = 1, bit 2 (Wednesday) = 4, all-days = 127.
    await _patch_template_item_mask(db_session, item_id=item_mon["id"], mask=1)
    await _patch_template_item_mask(db_session, item_id=item_wed["id"], mask=4)
    # ``item_all`` keeps its default 127 — no UPDATE needed; the
    # column-default fired at INSERT time.
    await db_session.commit()

    ch = await _create_challenge(client)
    # 2026-01-05 is a Monday (weekday=0).
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=5,
        iso_date="2026-01-05",
        display_date="Lunes 05 de Enero",
    )
    # Sanity: confirm Python's calendar agrees the iso_date is Monday.
    assert date.fromisoformat("2026-01-05").weekday() == 0

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    # Inspect what the renderer was called with.
    assert len(mock_render["calls"]) == 1
    rendered_items = mock_render["calls"][0]["items"]
    rendered_labels = {ri.label for ri in rendered_items}
    # Mon-only (bit 0 set) AND All-days (every bit set) are rendered.
    # Wed-only (only bit 2 set) is filtered out — bit 0 is 0 in mask=4.
    assert rendered_labels == {"Mon-only", "All-days"}, (
        f"Expected {{Mon-only, All-days}} on a Monday page; got "
        f"{rendered_labels}"
    )


@pytest.mark.asyncio
async def test_render_includes_all_items_when_mask_is_default(
    client: AsyncClient,
    mock_render: dict[str, Any],
) -> None:
    """Backward-compat: items left at the default ``127`` render every day.

    A row that never touches ``weekdays_mask`` keeps the column-default
    ``127`` (all bits set), which matches every weekday. The render
    filter must be a strict no-op for those items regardless of the
    page's calendar date.
    """

    tpl = await _create_template(client)
    await _create_template_item(client, tpl["id"], label="alpha")
    await _create_template_item(client, tpl["id"], label="beta")
    await _create_template_item(client, tpl["id"], label="gamma")

    ch = await _create_challenge(client)
    # Pick an arbitrary mid-week day — Wednesday 2026-01-07 (weekday=2).
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=7,
        iso_date="2026-01-07",
        display_date="Miércoles 07 de Enero",
    )

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    assert len(mock_render["calls"]) == 1
    rendered_labels = {ri.label for ri in mock_render["calls"][0]["items"]}
    # All three items were created with the default mask, so all three
    # land on every page — no surprises.
    assert rendered_labels == {"alpha", "beta", "gamma"}


@pytest.mark.asyncio
async def test_render_excludes_item_when_weekday_bit_unset(
    client: AsyncClient,
    mock_render: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Single-item negative case: a Tuesday-only item is dropped on a Monday page.

    Pins the bit-test direction: ``weekdays_mask & weekday_bit`` MUST
    return zero when the weekday bit is unset. A regression that
    accidentally inverted the comparison would let every item leak
    onto every page.
    """

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"], label="Tue-only")
    # Tuesday is bit 1 → mask = 2.
    await _patch_template_item_mask(db_session, item_id=item["id"], mask=2)
    await db_session.commit()

    ch = await _create_challenge(client)
    # 2026-01-05 is a Monday (weekday=0); bit 0 is unset in mask=2,
    # so the item must be filtered out.
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=5,
        iso_date="2026-01-05",
        display_date="Lunes 05 de Enero",
    )

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    assert len(mock_render["calls"]) == 1
    # Tuesday-only on a Monday page → empty items list.
    assert mock_render["calls"][0]["items"] == []


@pytest.mark.asyncio
async def test_render_uses_iso_date_weekday_not_today(
    client: AsyncClient,
    mock_render: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Defensive: the filter reads ``page.iso_date.weekday()``, not today's.

    A page seeded with ``iso_date='2026-01-05'`` (a Monday) MUST
    apply the Monday weekday bit even when the test runs on a
    completely different calendar weekday. Without this guarantee,
    a re-render of an older page could swap items in/out depending
    on when the user re-rendered, which would silently break the
    "what was on the printed page" invariant.
    """

    tpl = await _create_template(client)
    item_mon = await _create_template_item(client, tpl["id"], label="Mon-bit")
    item_sat = await _create_template_item(client, tpl["id"], label="Sat-bit")

    # Monday = bit 0 (mask=1), Saturday = bit 5 (mask=32).
    await _patch_template_item_mask(db_session, item_id=item_mon["id"], mask=1)
    await _patch_template_item_mask(db_session, item_id=item_sat["id"], mask=32)
    await db_session.commit()

    ch = await _create_challenge(client)
    # iso_date is a Monday regardless of when the test runs.
    page = await _create_page(
        client,
        ch["id"],
        tpl["id"],
        challenge_day=5,
        iso_date="2026-01-05",
        display_date="Lunes 05 de Enero",
    )

    response = await client.post(f"/api/v1/pages/{page['id']}/render")

    assert response.status_code == 200, response.text
    assert len(mock_render["calls"]) == 1
    rendered_labels = {ri.label for ri in mock_render["calls"][0]["items"]}
    # The Monday-bit item lands; the Saturday-bit item does not —
    # ``page.iso_date.weekday()`` is 0 (Monday) and bit 0 is unset
    # in mask=32.
    assert rendered_labels == {"Mon-bit"}, (
        f"Expected only Mon-bit on a Monday-iso_date page; got "
        f"{rendered_labels}. The filter must read iso_date.weekday(), "
        f"not date.today().weekday()."
    )
