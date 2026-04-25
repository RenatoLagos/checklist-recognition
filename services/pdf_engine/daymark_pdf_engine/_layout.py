"""Canonical page layout constants — single source of truth (post-M7 polish).

Both ``roi.py`` (which emits checkbox bboxes for the scan_engine) and
``page.css.j2`` (which renders the printable page) consume the values
here. Before this module existed, the same dimensions were duplicated in
two places and could silently drift — a bump to ``.placeholder.checkbox``
in CSS without a matching tweak to ``_CHECKBOX_SIZE_MM`` in roi.py would
mis-place every bbox.

**Invariant:** anything that affects the vertical position of an item
row, the page margins, or the size of the checkbox/QR block lives HERE
and only here. Adding a new dimension? Put it on ``PageLayout`` first,
then reference it from both the CSS template and roi.py — never inline a
value at the call site.

The dataclass is frozen so the singleton can be safely shared across
threads + render calls. Values are floats for type uniformity (matches
the historical roi.py constants); CSS treats ``18.0mm`` and ``18mm``
identically, so a ``.0`` suffix in the rendered output is cosmetic.

Usage::

    from daymark_pdf_engine._layout import LAYOUT
    margin = LAYOUT.margin_top_mm  # → 18.0

The module is intentionally module-private (leading underscore). The
public ``daymark_pdf_engine`` package re-exports nothing from here — the
constants are an implementation detail of the rendering pipeline, not a
contract for external callers.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PageLayout:
    """Frozen container of page dimensions in millimetres.

    Field semantics mirror the historical ``_*_MM`` module constants in
    ``roi.py``. See per-field docstrings below for the reasoning behind
    each value (most are dictated by the printable layout, e.g. the QR
    block dominating the header band).
    """

    # Page margins per ``@page`` rule. A4 uses 18/16; Letter uses
    # .75in/.6in (~19.05/15.24mm) — close enough to A4 that the bbox is
    # treated as page-relative and the downstream scan_engine consumer
    # normalizes against the actual paper size in the photograph.
    margin_top_mm: float = 18.0
    margin_bottom_mm: float = 18.0
    margin_left_mm: float = 16.0
    margin_right_mm: float = 16.0

    # Header band: title + subtitle live in a flex row alongside the QR
    # block. The whole ``.page-header`` occupies whichever child is
    # taller — in practice the QR block dominates because 30mm > the
    # 18pt title + 11pt subtitle stack.
    header_height_mm: float = 30.0

    # QR placeholder / rendered QR image — both branches in the template
    # use this exact square so the swap is invisible to layout.
    qr_size_mm: float = 30.0

    # Meta block: ``.meta`` between header and items. 6mm top + 6mm
    # bottom margin around the day-of-total (~14pt + 2mm) and dates
    # (~10pt) stack — total ~23mm.
    meta_height_mm: float = 23.0  # 6 + 11 + 6

    # Items heading: ``.items h2`` at 12pt + 3mm bottom margin.
    items_heading_height_mm: float = 7.5  # 4.5 + 3

    # Per-item row: ``.item li`` carries 2mm top + 2mm bottom padding
    # around a flex row whose height tracks the tallest child. The
    # text label (1em ≈ 3.5mm at 10pt) is the tallest by a hair, so the
    # total row height is ~7.5mm. The dashed bottom-border is sub-mm
    # and folded in below for safety.
    item_row_height_mm: float = 7.5

    # Checkbox geometry — ``.placeholder.checkbox``: 4.5mm square. Sits
    # at the rightmost end of the ``.item`` flex row, gap 4mm from the
    # label.
    checkbox_size_mm: float = 4.5


# Module-level singleton consumed by both ``roi.py`` and the CSS Jinja
# template. A plain default-constructed instance — no env-driven
# overrides for v1; layout is a static print contract.
LAYOUT: PageLayout = PageLayout()


__all__ = ["PageLayout", "LAYOUT"]
