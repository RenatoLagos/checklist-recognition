"""Tests for the 3 PDF design variants (Phase 4).

Variants share the same LAYOUT (margins, header height, item row 10mm,
checkbox 5mm, grid 1fr/auto) — they differ ONLY in decorative CSS. This
suite proves:

1. The default variant kwarg matches the explicit ``'default'`` call
   (backwards compatibility).
2. Each variant's CSS carries its signature decorative bytes (color,
   font-family, decorative pseudo) so the rendered HTML is visibly
   distinct.
3. The layout dimensions are byte-equivalent across variants — the
   ``@page margin`` and the checkbox box dimensions stay constant. This
   is the contract that lets ``roi.py`` operate identically across
   variants without knowing which one rendered.
4. ``render_page_to_path`` accepts the variant kwarg end-to-end and
   produces a valid PDF (magic-bytes smoke).
5. Unknown variant raises a clean :class:`ValueError`.

The CSS-substring assertions are deliberately on highly-distinctive
tokens: a color hex like ``#1e3a5f`` only appears in the corporate
variant, ``Liberation Serif`` only in elegant, ``:nth-child(even)``
only in corporate's zebra rule, etc. If any of these collisions ever
become ambiguous (e.g. a base rule starts using ``:nth-child``), the
assertions need to tighten — but as of Phase 4 they're load-bearing.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from daymark_pdf_engine import (
    DEFAULT_VARIANT,
    PDF_VARIANTS,
    PdfVariant,
    RenderItem,
    render_page_to_path,
)
from daymark_pdf_engine.context import build_context
from daymark_pdf_engine.render import render_html


def _ctx(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "template_title": "Hábitos Diarios",
        "template_subtitle": "Rutina mañanera",
        "template_language": "es",
        "paper_size": "A4",
        "items": [
            RenderItem(label="Agua 2L", position_index=0),
            RenderItem(label="Reflexión", position_index=1),
        ],
        "challenge_day": 7,
        "challenge_total": 30,
        "iso_date": date(2026, 4, 23),
        "display_date": "23 de abril de 2026",
    }
    base.update(overrides)
    return build_context(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Constants + defaults
# --------------------------------------------------------------------------


def test_pdf_variants_constant_shape() -> None:
    """``PDF_VARIANTS`` is the canonical closed set; ``DEFAULT_VARIANT`` is 'default'."""

    assert isinstance(PDF_VARIANTS, tuple)
    assert PDF_VARIANTS == ("default", "corporate", "elegant")
    assert DEFAULT_VARIANT == "default"
    # Sanity: no duplicates.
    assert len(set(PDF_VARIANTS)) == len(PDF_VARIANTS)


def test_render_html_default_variant_matches_no_kwarg() -> None:
    """Calling render_html(ctx) defaults to the 'default' variant.

    The two outputs must be byte-equivalent — the kwarg-less call is the
    backwards-compatible path that pre-Phase-4 callers (and the existing
    ``test_render_html.py`` suite) rely on.
    """

    no_kwarg = render_html(_ctx())
    explicit = render_html(_ctx(), variant="default")
    assert no_kwarg == explicit


def test_render_html_unknown_variant_raises() -> None:
    """An unknown variant name surfaces as ValueError, not TemplateNotFound."""

    with pytest.raises(ValueError, match="Unknown PDF variant"):
        render_html(_ctx(), variant="unknown")  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Variant signature bytes — colors, fonts, decorative pseudos
# --------------------------------------------------------------------------


def test_render_html_default_keeps_teal_accent() -> None:
    """The default variant keeps the teal #1f4e5f accent unchanged."""

    html = render_html(_ctx(), variant="default")
    assert "#1f4e5f" in html


def test_render_html_corporate_contains_navy_accent() -> None:
    """The corporate variant carries the navy #1e3a5f accent."""

    html = render_html(_ctx(), variant="corporate")
    assert "#1e3a5f" in html
    # Default-only token must NOT appear (no teal in corporate).
    assert "#1f4e5f" not in html


def test_render_html_corporate_zebra_pseudo() -> None:
    """Zebra striping rule appears in corporate."""

    html = render_html(_ctx(), variant="corporate")
    assert ":nth-child(even)" in html


def test_render_html_elegant_contains_bordeaux_accent() -> None:
    """The elegant variant carries the bordeaux #7a3c3c accent."""

    html = render_html(_ctx(), variant="elegant")
    assert "#7a3c3c" in html


def test_render_html_elegant_uses_serif_font() -> None:
    """The elegant variant declares Liberation Serif on the body."""

    html = render_html(_ctx(), variant="elegant")
    assert "Liberation Serif" in html


def test_render_html_elegant_emits_ornament_glyph() -> None:
    """Elegant uses an ornament glyph via .items::before pseudo."""

    html = render_html(_ctx(), variant="elegant")
    # Decorative ornament (escaped as \00B7 — the Unicode middle dot).
    assert "\\00B7" in html
    assert ".items::before" in html


# --------------------------------------------------------------------------
# Layout invariant — geometry MUST match across variants
# --------------------------------------------------------------------------


def _extract_at_page_margin(css_html: str) -> str | None:
    """Return the ``margin: ...`` declaration inside the ``@page`` rule, or None."""

    # Match: @page { ... margin: <value>; ... }
    match = re.search(
        r"@page\s*\{[^}]*margin:\s*([^;]+);",
        css_html,
        flags=re.DOTALL,
    )
    return match.group(1).strip() if match else None


def _extract_checkbox_dimensions(css_html: str) -> tuple[str, str] | None:
    """Return (width, height) of ``.placeholder.checkbox``, or None."""

    block_match = re.search(
        r"\.placeholder\.checkbox\s*\{([^}]+)\}",
        css_html,
        flags=re.DOTALL,
    )
    if not block_match:
        return None
    block = block_match.group(1)
    width_match = re.search(r"width:\s*([^;]+);", block)
    height_match = re.search(r"height:\s*([^;]+);", block)
    if not width_match or not height_match:
        return None
    return width_match.group(1).strip(), height_match.group(1).strip()


def test_render_html_all_variants_share_page_margin() -> None:
    """Every variant emits the same ``@page margin`` (LAYOUT contract).

    A drift here would shift the page coordinate origin and ROI bboxes
    would mis-align — this is the canary for the "layout invariant".
    """

    margins: set[str] = set()
    for variant in PDF_VARIANTS:
        html = render_html(_ctx(), variant=variant)
        margin = _extract_at_page_margin(html)
        assert margin is not None, f"variant={variant!r} missing @page margin"
        margins.add(margin)

    assert len(margins) == 1, (
        f"@page margin drifted across variants: {sorted(margins)!r} — "
        "variants MUST share LAYOUT"
    )


def test_render_html_all_variants_share_checkbox_dimensions() -> None:
    """Every variant emits the same ``.placeholder.checkbox`` w/h.

    Checkbox geometry is the most ROI-sensitive dimension on the page —
    a drift here would have ``compute_roi_map`` emitting bboxes that
    don't crop the printed checkbox. Locking it across variants is the
    second canary (alongside ``@page margin``) for the layout contract.
    """

    dimensions: set[tuple[str, str]] = set()
    for variant in PDF_VARIANTS:
        html = render_html(_ctx(), variant=variant)
        dims = _extract_checkbox_dimensions(html)
        assert dims is not None, (
            f"variant={variant!r} missing .placeholder.checkbox width/height"
        )
        dimensions.add(dims)

    assert len(dimensions) == 1, (
        f".placeholder.checkbox dimensions drifted across variants: "
        f"{sorted(dimensions)!r} — variants MUST share LAYOUT"
    )


# --------------------------------------------------------------------------
# End-to-end PDF emission — variant kwarg flows through io.py
# --------------------------------------------------------------------------


@pytest.mark.parametrize("variant", PDF_VARIANTS)
def test_render_page_to_path_accepts_variant(
    tmp_path: Path,
    variant: PdfVariant,
) -> None:
    """Each variant produces a valid PDF on disk via the orchestrator.

    Hits the real WeasyPrint pipeline end-to-end so a CSS rule that
    breaks the engine (e.g. an unsupported pseudo) blows up here, not
    silently in production.
    """

    page_id = uuid4()
    out = render_page_to_path(
        page_id=page_id,
        pdf_root=tmp_path,
        variant=variant,
        template_title="Test Template",
        template_subtitle="Subtitle",
        template_language="es",
        paper_size="A4",
        items=[RenderItem(label="Meditate", position_index=0)],
        challenge_day=1,
        challenge_total=30,
        iso_date=date(2026, 4, 25),
        display_date="25 abr 2026",
    )

    assert out == tmp_path / f"{page_id}.pdf"
    assert out.exists()
    head = out.read_bytes()[:8]
    assert head.startswith(b"%PDF-"), (
        f"variant={variant!r} produced invalid PDF prefix: {head!r}"
    )
    assert out.stat().st_size > 1024, (
        f"variant={variant!r} produced suspiciously small PDF "
        f"({out.stat().st_size} bytes)"
    )
