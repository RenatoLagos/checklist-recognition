"""Pure ROI bbox emission for boolean items on a printed page (M7).

The scan pipeline (M7 / ADR-041) needs deterministic checkbox geometry
to crop the right region out of a photographed page. Rather than build a
separate "scan layout" template, we compute the bbox from the SAME
layout assumptions ``page.html.j2`` + ``page.css`` use to render the
PDF. As long as those assumptions stay frozen in lockstep, the bbox we
emit at render time matches the position of the checkbox the user
eventually fills in with a pen.

Coupling ledger (must move together):
* ``@page`` margins in ``page.css`` — top/bottom 18mm, left/right 16mm.
* Header height — h1 (18pt) + subtitle (11pt) + QR-block height
  (30mm).
* Meta block — 6mm top margin + day-of-total (14pt + 2mm) + dates
  (10pt) + 6mm bottom margin.
* Items section — h2 (12pt) + 3mm bottom margin, then ``<ul>`` of
  items with row padding 2mm above + 2mm below + 1px dashed border.
* Checkbox — 4.5mm × 4.5mm; sits at the right edge of the item row.

Constants below mirror those values exactly. A change to ``page.css``
that affects layout MUST be paired with a constant update here AND a
fixture-frozen test (test_roi.py) that re-locks the bbox values.

The function is pure — no I/O, no clock, no logging. Same inputs always
produce byte-identical output. Tests can therefore lock the dict shape
with a static fixture and any layout drift fails loudly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID


# ---------------------------------------------------------------------------
# Paper dimensions (mm) — A4 + Letter only, matching the renderer's
# supported set. WeasyPrint's ``@page { size: Letter }`` produces
# 215.9 × 279.4mm; A4 is 210 × 297mm.
# ---------------------------------------------------------------------------

_PAPER_DIMS_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "Letter": (215.9, 279.4),
}


# ---------------------------------------------------------------------------
# Layout constants — frozen from page.css + page.html.j2 (M5/M6).
# Anything that affects vertical position of an item row must live here.
# ---------------------------------------------------------------------------

# Page margins per @page rule. A4 uses 18/16; Letter uses .75in/.6in,
# which converts to ~19.05/15.24mm — close enough to A4 that we keep
# a single constant pair (the bbox is page-relative anyway, so the
# downstream scan_engine consumer normalizes against the actual paper
# size it sees in the photograph).
_MARGIN_TOP_MM = 18.0
_MARGIN_BOTTOM_MM = 18.0
_MARGIN_LEFT_MM = 16.0
_MARGIN_RIGHT_MM = 16.0

# Header band: title + subtitle live in a flex row alongside a 30mm QR
# block. The whole .page-header occupies whichever is taller — in
# practice the QR block dominates because 30mm > the 18pt title +
# 11pt subtitle stack.
_HEADER_HEIGHT_MM = 30.0

# Meta block: the .meta section between header and items. h1.subtitle
# adds 2mm; .meta carries 6mm top + 6mm bottom plus its own height
# (~14pt day-of-total + 2mm + 10pt dates ≈ 11mm).
_META_HEIGHT_MM = 6.0 + 11.0 + 6.0

# Items heading: h2 at 12pt + 3mm bottom margin (page.css line ~96).
_ITEMS_HEADING_HEIGHT_MM = 4.5 + 3.0

# Per-item row: the .item li carries 2mm top + 2mm bottom padding
# around a flex row whose height tracks the tallest child. The text
# placeholder (1em ≈ 3.5mm at 10pt) is the tallest by a hair, so the
# total row height is ~7.5mm. The dashed bottom-border is sub-mm and
# folded in below for safety.
_ITEM_ROW_HEIGHT_MM = 7.5

# Checkbox geometry — page.css ``.placeholder.checkbox``: 4.5mm square.
# Sits at the rightmost end of the .item flex row, gap 4mm from the
# label.
_CHECKBOX_SIZE_MM = 4.5


# ---------------------------------------------------------------------------
# Public DTOs / API
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoiInputItem:
    """One item descriptor for ROI computation.

    The router synthesizes this from the ORM ``TemplateItem`` rows.
    Carries only the fields ROI cares about — no labels, no
    descriptions, no other CV-related metadata. Frozen because a render
    is a single point-in-time snapshot; mutating the input mid-compute
    would be a footgun.

    Attributes:
        template_item_id: UUID (or its string form) of the source
            ``TemplateItem``. Becomes the dict key in the output map.
            Accepting both shapes keeps the call site free of
            ``str(uuid)`` boilerplate.
        type: One of ``checkbox`` / ``text`` / ``number``. ROI emission
            in M7 is boolean-only (ADR-039) — text and number items
            are silently dropped from the output map.
        position_index: Sort key. The renderer filters + sorts before
            calling; we inherit that order to compute vertical
            position. Two items must NOT share a position_index on the
            same template (DB-side guard, not enforced here).
    """

    template_item_id: UUID | str
    type: str
    position_index: int


def compute_roi_map(
    items: list[RoiInputItem],
    paper_size: str,
) -> dict[str, dict[str, float]]:
    """Compute per-boolean-item ROI bboxes for a printed page.

    Mirrors the layout assumptions baked into ``page.html.j2`` and
    ``page.css``. Returns a dict keyed by stringified
    ``template_item_id`` whose values are ``{x, y, w, h}`` in
    page-relative fractions on ``[0, 1]``.

    Only items with ``type == "checkbox"`` appear in the output. Text
    and number items are skipped per ADR-039 (M7 boolean-only). The
    full list is still passed in (with all types) because the vertical
    offset of any given checkbox depends on how many earlier rows
    appear above it on the printed page — including non-boolean rows.

    Args:
        items: All active items in render order. Each carries the
            ``template_item_id`` (used as the output key), the
            ``type`` discriminator, and the ``position_index``. The
            input list MUST already be filtered to active items and
            sorted by ``position_index`` ascending — same contract
            ``render_html`` consumes. We do NOT re-sort here so a
            caller that needs a different order (e.g. a hypothetical
            multi-section layout) gets predictable output.
        paper_size: ``"A4"`` or ``"Letter"`` — drives the page
            dimensions. Unknown values raise ``ValueError`` rather
            than silently defaulting; a typo at the router would
            otherwise produce wrong bboxes that pass every other
            check.

    Returns:
        ``dict[str, dict[str, float]]`` — ``{"<uuid_str>": {"x": ...,
        "y": ..., "w": ..., "h": ...}}``. Empty dict when no boolean
        items appear in ``items``. The dict is freshly allocated; the
        caller can safely mutate it (e.g. merge into existing
        ``roi_config`` JSON).

    Raises:
        ValueError: When ``paper_size`` is not in
            ``{"A4", "Letter"}``.
    """

    if paper_size not in _PAPER_DIMS_MM:
        raise ValueError(
            f"Unsupported paper_size {paper_size!r}; expected one of "
            f"{sorted(_PAPER_DIMS_MM)}"
        )

    page_w_mm, page_h_mm = _PAPER_DIMS_MM[paper_size]

    # Vertical offset of the first item row's TOP edge (mm from page
    # top). Everything above the items <ul> contributes a fixed band:
    #   margin-top + header + meta + items-heading
    items_top_mm = (
        _MARGIN_TOP_MM
        + _HEADER_HEIGHT_MM
        + _META_HEIGHT_MM
        + _ITEMS_HEADING_HEIGHT_MM
    )

    # Right edge of the content column (mm from page left). Checkboxes
    # sit flush against this edge.
    content_right_mm = page_w_mm - _MARGIN_RIGHT_MM

    # Centre the checkbox vertically within its row. Row height includes
    # the 2mm top + 2mm bottom padding; the checkbox itself is 4.5mm so
    # the half-gap is (row_height - checkbox_size) / 2.
    half_gap_mm = max(0.0, (_ITEM_ROW_HEIGHT_MM - _CHECKBOX_SIZE_MM) / 2.0)

    out: dict[str, dict[str, float]] = {}

    # The vertical band any given item occupies depends on its
    # POSITION in the rendered list, not on its index in ``items`` —
    # but with the contract above (filtered + sorted), the two are
    # identical. We iterate over the input list directly.
    for row_idx, item in enumerate(items):
        if item.type != "checkbox":
            continue

        row_top_mm = items_top_mm + row_idx * _ITEM_ROW_HEIGHT_MM
        checkbox_top_mm = row_top_mm + half_gap_mm
        checkbox_left_mm = content_right_mm - _CHECKBOX_SIZE_MM

        bbox = {
            "x": checkbox_left_mm / page_w_mm,
            "y": checkbox_top_mm / page_h_mm,
            "w": _CHECKBOX_SIZE_MM / page_w_mm,
            "h": _CHECKBOX_SIZE_MM / page_h_mm,
        }
        out[str(item.template_item_id)] = bbox

    return out


__all__ = ["RoiInputItem", "compute_roi_map"]
