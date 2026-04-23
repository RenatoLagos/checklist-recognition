"""End-to-end smoke: exercise WeasyPrint and assert real PDF bytes.

This is the ONE test in the renderer suite that actually calls
``weasyprint.HTML(...).write_pdf()``. All other tests mock at the
``html_to_pdf_bytes`` boundary for speed. Budget ~1s.
"""

from __future__ import annotations

from datetime import date

from daymark_pdf_engine.context import RenderItem, build_context
from daymark_pdf_engine.render import html_to_pdf_bytes, render_html


def test_render_emits_real_pdf_bytes() -> None:
    """Spec pdf-content — a realistic context produces a valid PDF."""

    context = build_context(
        template_title="Hábitos Diarios",
        template_subtitle="Rutina mañanera",
        template_language="es",
        paper_size="A4",
        items=[
            RenderItem(type="checkbox", label="Agua 2L", position_index=0),
            RenderItem(type="text", label="Reflexión", position_index=1),
            RenderItem(type="number", label="Pasos caminados", position_index=2),
        ],
        challenge_day=7,
        challenge_total=30,
        iso_date=date(2026, 4, 23),
        display_date="23 de abril de 2026",
    )

    html = render_html(context)
    pdf_bytes = html_to_pdf_bytes(html, "A4")

    # PDF magic — ``%PDF-1.x`` is the first 6 bytes of any conforming
    # PDF file.
    assert pdf_bytes.startswith(b"%PDF-1."), (
        f"unexpected PDF prefix: {pdf_bytes[:16]!r}"
    )
    # Size sanity — a one-page Daymark PDF is a few KB minimum. If this
    # trips it usually means WeasyPrint emitted an empty document.
    assert len(pdf_bytes) > 1024, f"suspiciously small PDF: {len(pdf_bytes)} bytes"
