"""Regenerate the static PNG variant thumbnails shown in PdfVariantPickerDialog.

The picker modal at ``apps/web/components/pages/PdfVariantPickerDialog.tsx``
loads three pre-rendered images from ``apps/web/public/pdf-previews/`` —
one per variant. They were originally hand-generated in M9 with sample
Spanish data; this script regenerates them deterministically with the
**current** renderer pipeline AND the **current** date format
(``format_page_date_title``) so the previews match what the user actually
gets when they download.

Run inside the api container:

    docker compose exec api python -m scripts.regenerate_pdf_previews

The script writes directly to ``apps/web/public/pdf-previews/{variant}.png``
on the bind-mounted host filesystem (the api container does NOT mount
apps/web, so the script writes to ``/app/preview-out/`` inside the
container — the caller is expected to copy them out, or run the script
from a host venv that has the daymark_pdf_engine package importable).

Sample data is hard-coded English so the rendered preview matches the
locked "Friday 1 May 2026" title format. Anchored on a Friday on purpose
(matches the locked example).
"""

from __future__ import annotations

import io
import sys
from datetime import date
from pathlib import Path

import pypdfium2 as pdfium

from daymark_api.date_format import format_page_date_title
from daymark_pdf_engine.context import RenderItem, build_context
from daymark_pdf_engine.qr import build_qr_payload, encode_qr_png, qr_data_uri
from daymark_pdf_engine.render import html_to_pdf_bytes, render_html

# 2026-05-01 is a Friday → renders as "Friday 1 May 2026", matching the
# locked example the user pinned for the title format.
_PREVIEW_DATE = date(2026, 5, 1)
_VARIANTS: tuple[str, ...] = ("default", "corporate", "elegant")
# 150 DPI produces ~50-70 KB PNGs at A4 — comparable to the M9 originals.
_DPI = 150


def _build_sample_pdf(variant: str) -> bytes:
    """Render a sample one-page PDF for the given variant.

    Uses generic English habit-tracker copy that should look intelligible
    to anyone landing on the variant picker.
    """

    items = [
        RenderItem(label="Drink 2L of water", position_index=0),
        RenderItem(label="Read for 30 minutes", position_index=1),
        RenderItem(label="Stretch + mobility", position_index=2),
        RenderItem(label="Meditate", position_index=3),
        RenderItem(label="Walk 8 000 steps", position_index=4),
    ]

    qr_payload = build_qr_payload(
        page_id="00000000-0000-0000-0000-000000000000",
        challenge_day=1,
    )
    qr_png = encode_qr_png(qr_payload)
    data_uri = qr_data_uri(qr_png)

    context = build_context(
        template_title="Daily Habits",
        template_subtitle="Sample preview",
        template_language="en",
        paper_size="A4",
        items=items,
        challenge_day=1,
        challenge_total=30,
        iso_date=_PREVIEW_DATE,
        display_date=format_page_date_title(_PREVIEW_DATE),
        qr_data_uri=data_uri,
    )

    html = render_html(context, variant=variant)
    return html_to_pdf_bytes(html, "A4")


def _pdf_first_page_to_png(pdf_bytes: bytes, dpi: int = _DPI) -> bytes:
    """Render PDF page 1 → PNG bytes via pypdfium2.

    PDFium's ``render`` returns a PIL-style bitmap; we ask it to emit
    PNG via the bundled ``to_pil`` → ``save`` round-trip without
    importing Pillow at the module level (PDFium ships its own PIL-shim).
    """

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        page = pdf[0]
        # ``scale = dpi / 72`` because PDF user-space units are 1/72 inch.
        bitmap = page.render(scale=dpi / 72.0)
        try:
            pil_image = bitmap.to_pil()
            buffer = io.BytesIO()
            pil_image.save(buffer, format="PNG", optimize=True)
            return buffer.getvalue()
        finally:
            bitmap.close()
    finally:
        pdf.close()


def main(argv: list[str]) -> int:
    """Regenerate every variant PNG. Returns process exit code."""

    if len(argv) > 1:
        out_dir = Path(argv[1])
    else:
        # Default writes inside the container; the caller copies them out
        # or runs from a host venv where the path resolves to apps/web.
        out_dir = Path("/app/preview-out")

    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Regenerating variant previews → {out_dir}")
    for variant in _VARIANTS:
        print(f"  {variant} … ", end="", flush=True)
        pdf_bytes = _build_sample_pdf(variant)
        png_bytes = _pdf_first_page_to_png(pdf_bytes)
        target = out_dir / f"{variant}.png"
        target.write_bytes(png_bytes)
        print(f"{len(png_bytes):,} bytes ({target})")

    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
