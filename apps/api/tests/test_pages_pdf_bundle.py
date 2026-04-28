"""End-to-end tests for the M11 follow-up PDF bundle download.

Covers ``GET /api/v1/challenges/{challenge_id}/pdf-bundle?pdf_variant=...``,
which renders every page in a challenge with the requested variant and
streams a single concatenated PDF back to the caller.

Test strategy mirrors :mod:`test_pages_render`:

* The renderer is monkeypatched at the router boundary
  (``daymark_api.routers.pages.render_html`` +
  ``daymark_api.routers.pages.html_to_pdf_bytes``) so the suite does not
  invoke WeasyPrint. The stub builds a minimal but VALID single-page PDF
  per leg so :class:`pypdf.PdfReader` accepts it during concatenation —
  ``b"%PDF-..."`` filler does not parse as a real PDF.
* A multi-page happy-path test asserts the bundle parses as a valid PDF
  with one page per challenge page (proving concatenation works).
* The variant override path asserts the chosen ``pdf_variant`` is the
  one threaded into the renderer for every leg, regardless of the
  template's persisted preference.
* 404 (cross-user, no-pages) and 422 (invalid variant) tests probe the
  early guard branches.
"""

from __future__ import annotations

import io
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from pypdf import PdfReader, PdfWriter
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.user import User


# ---------------------------------------------------------------------------
# Helpers — copied from test_pages_render so each test reads top-down.
# ---------------------------------------------------------------------------


async def _create_template(
    client: AsyncClient,
    *,
    name: str = "tpl",
) -> dict[str, Any]:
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
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={"label": label},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(
    client: AsyncClient,
    *,
    name: str = "Bundle Test",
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
    display_date: str = "Day",
) -> dict[str, Any]:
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
# Renderer stubs
#
# pypdf REQUIRES a real PDF in each leg — a ``b"%PDF-..."`` placeholder
# fails to parse and the writer.append() call explodes. The simplest
# minimal-valid PDF is a one-page document built by pypdf itself; we
# generate one per leg here so the bundle is itself a valid PDF the
# tests can parse and count pages on.
# ---------------------------------------------------------------------------


def _make_one_page_pdf_bytes() -> bytes:
    """Return a minimally-valid one-page PDF as ``bytes``.

    Built by pypdf so it parses cleanly through :class:`PdfReader`.
    """

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)  # A4 in points
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def mock_bundle_render(
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    """Stub the in-memory render chain used by the bundle endpoint.

    The bundle endpoint calls ``build_context`` → ``render_html`` →
    ``html_to_pdf_bytes`` directly (NOT ``render_page_to_path``) so this
    fixture stubs the last two steps. Each stubbed render produces a
    valid one-page PDF; the test suite asserts on the number of pages
    in the concatenated bundle and on the variant threaded through.
    """

    calls: list[dict[str, Any]] = []

    def _stub_render_html(context: dict[str, Any], *, variant: str) -> str:
        calls.append({"variant": variant, "context": context})
        # The HTML string is consumed by ``html_to_pdf_bytes`` only — we
        # round-trip a sentinel so the next stub can read it back.
        return f"<html data-variant='{variant}'></html>"

    def _stub_html_to_pdf(html: str, paper_size: str) -> bytes:
        del html, paper_size
        return _make_one_page_pdf_bytes()

    monkeypatch.setattr(
        "daymark_api.routers.pages.render_html", _stub_render_html
    )
    monkeypatch.setattr(
        "daymark_api.routers.pages.html_to_pdf_bytes", _stub_html_to_pdf
    )

    return {"calls": calls}


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bundle_concatenates_every_page_into_one_pdf(
    client: AsyncClient,
    mock_bundle_render: dict[str, Any],
) -> None:
    """3 pages → bundle is a valid PDF with 3 pages, served as attachment."""

    tpl = await _create_template(client, name="Slug Me")
    await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client, name="Hydration 30")
    for day, iso in [(1, "2026-01-01"), (2, "2026-01-02"), (3, "2026-01-03")]:
        await _create_page(
            client,
            ch["id"],
            tpl["id"],
            challenge_day=day,
            iso_date=iso,
        )

    response = await client.get(
        f"/api/v1/challenges/{ch['id']}/pdf-bundle",
        params={"pdf_variant": "default"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment")
    # Slug must be lowercase, hyphenated, and end with -bundle.pdf.
    assert 'filename="hydration-30-bundle.pdf"' in disposition

    # Round-trip through pypdf to count pages — proves the concatenation
    # produced a valid multi-page PDF rather than just plumbing bytes.
    reader = PdfReader(io.BytesIO(response.content))
    assert len(reader.pages) == 3
    # Each page rendered through the stubbed chain exactly once.
    assert len(mock_bundle_render["calls"]) == 3


@pytest.mark.asyncio
async def test_bundle_overrides_variant_for_every_page(
    client: AsyncClient,
    mock_bundle_render: dict[str, Any],
) -> None:
    """Every leg of the bundle uses the QUERY variant, ignoring template state."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=1, iso_date="2026-01-01"
    )
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=2, iso_date="2026-01-02"
    )

    response = await client.get(
        f"/api/v1/challenges/{ch['id']}/pdf-bundle",
        params={"pdf_variant": "elegant"},
    )

    assert response.status_code == 200
    # Both render legs received variant='elegant' regardless of the
    # template's persisted ``pdf_variant`` (which defaults to 'default').
    variants = [call["variant"] for call in mock_bundle_render["calls"]]
    assert variants == ["elegant", "elegant"]


# ---------------------------------------------------------------------------
# 422 — variant validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bundle_invalid_variant_returns_422(
    client: AsyncClient,
    mock_bundle_render: dict[str, Any],
) -> None:
    """A variant outside the closed set returns 422 BEFORE any render runs."""

    tpl = await _create_template(client)
    ch = await _create_challenge(client)
    await _create_page(
        client, ch["id"], tpl["id"], challenge_day=1, iso_date="2026-01-01"
    )

    response = await client.get(
        f"/api/v1/challenges/{ch['id']}/pdf-bundle",
        params={"pdf_variant": "neon-pink"},
    )

    assert response.status_code == 422
    assert "neon-pink" in response.json()["detail"]
    # Renderer never invoked — guard fires before the loop.
    assert mock_bundle_render["calls"] == []


# ---------------------------------------------------------------------------
# 404 — empty challenge + cross-user
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bundle_empty_challenge_returns_404(
    client: AsyncClient,
    mock_bundle_render: dict[str, Any],
) -> None:
    """A challenge with no pages can't be bundled — 404 with a clear detail."""

    await _create_template(client)
    ch = await _create_challenge(client)

    response = await client.get(
        f"/api/v1/challenges/{ch['id']}/pdf-bundle",
        params={"pdf_variant": "default"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Challenge has no pages to bundle"}
    assert mock_bundle_render["calls"] == []


@pytest.mark.asyncio
async def test_bundle_cross_user_challenge_returns_404(
    client: AsyncClient,
    other_user: User,
    make_template: Any,
    make_challenge: Any,
    make_page_instance: Any,
    db_session: AsyncSession,
    mock_bundle_render: dict[str, Any],
) -> None:
    """User B's challenge is invisible to the seeded user — 404 + no render."""

    other_template = await make_template(other_user)
    other_challenge = await make_challenge(other_user)
    await make_page_instance(
        template=other_template,
        challenge=other_challenge,
        challenge_day=1,
        iso_date=date(2026, 1, 1),
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/challenges/{other_challenge.id}/pdf-bundle",
        params={"pdf_variant": "default"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Challenge not found"}
    # Renderer never invoked — scoping check fires before the loop.
    assert mock_bundle_render["calls"] == []


@pytest.mark.asyncio
async def test_bundle_unknown_challenge_returns_404(
    client: AsyncClient,
    mock_bundle_render: dict[str, Any],
) -> None:
    """An unknown challenge UUID returns 404 without invoking the renderer."""

    response = await client.get(
        f"/api/v1/challenges/{uuid4()}/pdf-bundle",
        params={"pdf_variant": "default"},
    )

    assert response.status_code == 404
    assert mock_bundle_render["calls"] == []
