"""End-to-end anti-drift tests for ``_layout.LAYOUT`` (post-M7 polish).

The point of ``_layout.py`` is to be the single source of truth for
page dimensions consumed by both ``roi.py`` (bbox emitter) and
``page.css.j2`` (CSS template). Before extraction, those two consumers
duplicated dimension constants and could silently drift — bumping
``.placeholder.checkbox`` in CSS without a matching tweak in roi.py
would mis-place every bbox.

These tests pin the contract end-to-end:

1. ``LAYOUT`` is a frozen ``PageLayout`` instance — typed, not a stray
   namespace.
2. Field values match the historical roi.py constants so the refactor
   is a true zero-visual-diff (Phase 1). Phase 2 will deliberately bump
   some values; THIS TEST will fail when that happens, which is the
   intended signal — update the expected values in lockstep with the
   bump.
3. Rendering ``page.css.j2`` actually substitutes the LAYOUT values —
   guards against a regression where someone hardcodes a dimension
   back into the template.
"""

from __future__ import annotations

from datetime import date

from daymark_pdf_engine._layout import LAYOUT, PageLayout
from daymark_pdf_engine.context import RenderItem, build_context
from daymark_pdf_engine.render import render_html


def test_layout_singleton_is_page_layout_instance() -> None:
    """``LAYOUT`` is a typed ``PageLayout`` — not an ad-hoc namespace."""

    assert isinstance(LAYOUT, PageLayout)


def test_layout_path_b_values() -> None:
    """Path B (scan-friendly redesign): bigger checkbox + roomier rows.

    History:
      Phase 1: checkbox 4.5mm, row 7.5mm, items_heading 7.5mm.
      Phase 2: checkbox 5.0mm, row 9.0mm, items_heading 2.0mm.
      Phase 3: row 9.0 → 10.0 to align ROI bbox y values with the
        rendered row height (5mm checkbox + 5mm padding ≈ 10mm).
      Path B (this rev): checkbox 5.0 → 15.0mm, row 10.0 → 24.0mm,
        items_heading 2.0 → 8.0mm. The user looked at a printed page and
        called the old layout hard to mark — bigger boxes + more
        breathing room is easier for a pencil X AND for the VLM to
        crop reliably. Margins stay at 18/16 (already exceed the
        spec-locked ≥10mm minimum on every side).

    A failing assertion here is the canary for the next visual-style
    bump — updating the expected value is intentional and pairs with
    a layout change in lockstep across roi.py + page.css.j2.
    """

    assert LAYOUT.margin_top_mm == 18.0
    assert LAYOUT.margin_bottom_mm == 18.0
    assert LAYOUT.margin_left_mm == 16.0
    assert LAYOUT.margin_right_mm == 16.0
    # Path B: every margin must be ≥ 10mm (spec-locked minimum).
    assert LAYOUT.margin_top_mm >= 10.0
    assert LAYOUT.margin_bottom_mm >= 10.0
    assert LAYOUT.margin_left_mm >= 10.0
    assert LAYOUT.margin_right_mm >= 10.0
    assert LAYOUT.header_height_mm == 30.0
    assert LAYOUT.qr_size_mm == 30.0
    assert LAYOUT.meta_height_mm == 23.0
    # Path B: ≥ 8mm gap between bottom of header (Day N + date) and
    # first item row.
    assert LAYOUT.items_heading_height_mm == 8.0
    assert LAYOUT.items_heading_height_mm >= 8.0
    assert LAYOUT.item_row_height_mm == 24.0
    assert LAYOUT.checkbox_size_mm == 15.0


def _ctx() -> dict[str, object]:
    return build_context(
        template_title="Hábitos",
        template_subtitle=None,
        template_language="es",
        paper_size="A4",
        items=[RenderItem(label="Item", position_index=0)],
        challenge_day=1,
        challenge_total=30,
        iso_date=date(2026, 4, 25),
        display_date="25 de abril de 2026",
    )


def test_rendered_css_contains_margin_values() -> None:
    """``@page`` rule in the rendered output uses LAYOUT margin values.

    Substring check — Jinja renders floats with a ``.0`` suffix
    (``18.0mm``), which CSS treats identically to ``18mm``.
    """

    html = render_html(_ctx())
    assert f"margin: {LAYOUT.margin_top_mm}mm {LAYOUT.margin_left_mm}mm" in html


def test_rendered_css_contains_qr_size() -> None:
    """``.qr-placeholder`` and ``.qr-code`` blocks use the LAYOUT QR size."""

    html = render_html(_ctx())
    # Both rules use a square — substring appears at least twice in the
    # rendered CSS (placeholder + qr-code blocks).
    expected = f"width: {LAYOUT.qr_size_mm}mm"
    assert html.count(expected) >= 2


def test_rendered_css_contains_checkbox_size() -> None:
    """``.placeholder.checkbox`` uses the LAYOUT checkbox size — not a literal."""

    html = render_html(_ctx())
    assert f"width: {LAYOUT.checkbox_size_mm}mm" in html
    assert f"height: {LAYOUT.checkbox_size_mm}mm" in html
