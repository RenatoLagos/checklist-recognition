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

    # Items heading: post-Phase-2, the ``<h2>`` is replaced by a thin
    # rule (``border-top``) above ``.items`` plus a small ``padding-top``.
    # Only ~2mm of vertical space contributes to the items_top offset
    # (the hairline + 4mm padding-top that adds visual breathing room
    # already lives inside the row band). 2mm captures the
    # rule + slight gap — see Phase-2 polish notes.
    items_heading_height_mm: float = 2.0

    # Per-item row: ``.item li`` carries 2.5mm top + 2.5mm bottom
    # padding around a flex row whose height tracks the tallest child.
    # Phase 3 (label-bigger fix): label runs at 12pt with line-height
    # 1.2 ≈ 5.08mm; checkbox is 5mm; padding contributes 5mm. The
    # taller side wins → row ≈ 10mm. Setting this to 10.0 (vs Phase-2's
    # 9.0) re-aligns ROI bbox y values with the physical page so scan
    # classification crops the correct row band — without this the
    # bbox at row N drifts ~1mm × N below the actual checkbox.
    item_row_height_mm: float = 10.0

    # Checkbox geometry — ``.placeholder.checkbox``: 5mm square (Phase 2
    # bump from 4.5mm so it's easier to mark by hand). Sits at the
    # rightmost end of the ``.item`` flex row, gap 4mm from the label.
    checkbox_size_mm: float = 5.0


# Module-level singleton consumed by both ``roi.py`` and the CSS Jinja
# template. A plain default-constructed instance — no env-driven
# overrides for v1; layout is a static print contract.
LAYOUT: PageLayout = PageLayout()


__all__ = ["PageLayout", "LAYOUT"]
