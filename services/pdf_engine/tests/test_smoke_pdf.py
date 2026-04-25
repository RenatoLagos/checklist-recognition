"""End-to-end smoke: exercise WeasyPrint and assert real PDF bytes.

This is the ONE test in the renderer suite that actually calls
``weasyprint.HTML(...).write_pdf()``. All other tests mock at the
``html_to_pdf_bytes`` boundary for speed. Budget ~1s.
"""

from __future__ import annotations

from datetime import date

from daymark_pdf_engine.context import RenderItem, build_context
from daymark_pdf_engine.qr import build_qr_payload, encode_qr_png, qr_data_uri
from daymark_pdf_engine.render import html_to_pdf_bytes, render_html


def test_render_emits_real_pdf_bytes() -> None:
    """Spec pdf-content — a realistic context produces a valid PDF."""

    context = build_context(
        template_title="Hábitos Diarios",
        template_subtitle="Rutina mañanera",
        template_language="es",
        paper_size="A4",
        items=[
            RenderItem(label="Agua 2L", position_index=0),
            RenderItem(label="Reflexión", position_index=1),
            RenderItem(label="Pasos caminados", position_index=2),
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


def test_render_emits_real_pdf_bytes_corporate_variant() -> None:
    """Corporate variant smoke — WeasyPrint accepts the variant CSS.

    Phase 4 sanity check: the corporate variant introduces
    ``:nth-child(even)`` zebra striping plus a tinted day-of-total
    band. If WeasyPrint chokes on any of those rules (it has historically
    been picky about pseudo-class selectors and background paints), this
    smoke catches it before a user ever sees a render-failed 500.
    """

    context = build_context(
        template_title="Hábitos Diarios",
        template_subtitle="Rutina mañanera",
        template_language="es",
        paper_size="A4",
        items=[
            RenderItem(label="Agua 2L", position_index=0),
            RenderItem(label="Reflexión", position_index=1),
        ],
        challenge_day=7,
        challenge_total=30,
        iso_date=date(2026, 4, 23),
        display_date="23 de abril de 2026",
    )

    html = render_html(context, variant="corporate")
    pdf_bytes = html_to_pdf_bytes(html, "A4")

    assert pdf_bytes.startswith(b"%PDF-1."), (
        f"unexpected PDF prefix: {pdf_bytes[:16]!r}"
    )
    assert len(pdf_bytes) > 1024, f"suspiciously small PDF: {len(pdf_bytes)} bytes"


def test_render_emits_pdf_with_embedded_qr(tmp_path: object) -> None:
    """M6 smoke — the full QR chain is wired through the template.

    Builds a real QR payload → encodes → data-URI-wraps → passes through
    build_context → render_html → asserts the data URI appears in the
    rendered HTML. PDF emission is kept out of this smoke (the M5 smoke
    above already covers WeasyPrint) to keep the suite budget tight.
    """

    del tmp_path  # not used — render_html does not write files
    payload = build_qr_payload(
        page_id="00000000-0000-0000-0000-000000000001",
        challenge_day=7,
    )
    png = encode_qr_png(payload)
    uri = qr_data_uri(png)

    context = build_context(
        template_title="Hábitos Diarios",
        template_subtitle="Rutina mañanera",
        template_language="es",
        paper_size="A4",
        items=[
            RenderItem(label="Agua 2L", position_index=0),
        ],
        challenge_day=7,
        challenge_total=30,
        iso_date=date(2026, 4, 23),
        display_date="23 de abril de 2026",
        qr_data_uri=uri,
    )
    html = render_html(context)

    # The rendered HTML must carry the data URI verbatim (|safe) — if
    # autoescape mangled it (ADR-033 regression), this substring check
    # trips immediately.
    assert uri in html
    assert 'class="qr-code"' in html
