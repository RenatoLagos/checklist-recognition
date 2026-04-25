"""Pure ROI bbox emission for items on a printed page (M7 + post-M7 polish).

The scan pipeline (M7 / ADR-041) needs deterministic checkbox geometry
to crop the right region out of a photographed page. Rather than build a
separate "scan layout" template, we compute the bbox from the SAME
layout assumptions ``page.html.j2`` + ``page.css.j2`` use to render the
PDF — both consume from ``_layout.LAYOUT``. As long as that singleton
stays the source of truth, the bbox we emit at render time matches the
position of the checkbox the user eventually fills in with a pen.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** every
item passed in is a checkbox, so this module no longer filters by type
and the ``RoiInputItem`` DTO no longer carries a type discriminator.
The list-of-items contract still matters because vertical position is a
function of how many rows precede a given item.

Coupling ledger: dimensional values are consumed from
``_layout.LAYOUT`` — the single source of truth shared with
``page.css.j2`` (rendered via Jinja in ``render.py``). See that module
for the canonical field definitions and per-value reasoning.

A change to ``LAYOUT`` propagates automatically to both this module and
the CSS template. Tests in ``test_roi.py`` pin the geometric SHAPE
(monotonic y-offset, bbox in [0, 1], etc.) rather than exact bbox
values, so a deliberate dimension bump won't trip them — but a
fixture-frozen drift test (``test_layout.py``) catches templating
regressions end-to-end.

The function is pure — no I/O, no clock, no logging. Same inputs always
produce byte-identical output. Tests can therefore lock the dict shape
with a static fixture and any layout drift fails loudly.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from ._layout import LAYOUT


# ---------------------------------------------------------------------------
# Paper dimensions (mm) — A4 + Letter only, matching the renderer's
# supported set. WeasyPrint's ``@page { size: Letter }`` produces
# 215.9 × 279.4mm; A4 is 210 × 297mm. These are PHYSICAL paper sizes,
# not layout choices, so they live here rather than on ``LAYOUT``.
# ---------------------------------------------------------------------------

_PAPER_DIMS_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "Letter": (215.9, 279.4),
}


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

    **Checkbox-only invariant (post-M7 polish):** every input is a
    checkbox, so the previous ``type`` discriminator is gone.

    Attributes:
        template_item_id: UUID (or its string form) of the source
            ``TemplateItem``. Becomes the dict key in the output map.
            Accepting both shapes keeps the call site free of
            ``str(uuid)`` boilerplate.
        position_index: Sort key. The renderer filters + sorts before
            calling; we inherit that order to compute vertical
            position. Two items must NOT share a position_index on the
            same template (DB-side guard, not enforced here).
    """

    template_item_id: UUID | str
    position_index: int


def compute_roi_map(
    items: list[RoiInputItem],
    paper_size: str,
) -> dict[str, dict[str, float]]:
    """Compute per-item ROI bboxes for a printed page.

    Mirrors the layout assumptions baked into ``page.html.j2`` and
    ``page.css.j2`` (both consume ``_layout.LAYOUT``). Returns a dict
    keyed by stringified
    ``template_item_id`` whose values are ``{x, y, w, h}`` in
    page-relative fractions on ``[0, 1]``.

    Every item in ``items`` produces a bbox — the previous boolean-only
    filter is gone after the post-M7 polish (every item is now a
    checkbox by definition).

    Args:
        items: All active items in render order. Each carries the
            ``template_item_id`` (used as the output key) and the
            ``position_index``. The input list MUST already be filtered
            to active items and sorted by ``position_index`` ascending —
            same contract ``render_html`` consumes. We do NOT re-sort
            here so a caller that needs a different order gets
            predictable output.
        paper_size: ``"A4"`` or ``"Letter"`` — drives the page
            dimensions. Unknown values raise ``ValueError`` rather
            than silently defaulting; a typo at the router would
            otherwise produce wrong bboxes that pass every other
            check.

    Returns:
        ``dict[str, dict[str, float]]`` — ``{"<uuid_str>": {"x": ...,
        "y": ..., "w": ..., "h": ...}}``. Empty dict when ``items`` is
        empty. The dict is freshly allocated; the caller can safely
        mutate it (e.g. merge into existing ``roi_config`` JSON).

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
        LAYOUT.margin_top_mm
        + LAYOUT.header_height_mm
        + LAYOUT.meta_height_mm
        + LAYOUT.items_heading_height_mm
    )

    # Right edge of the content column (mm from page left). Checkboxes
    # sit flush against this edge.
    content_right_mm = page_w_mm - LAYOUT.margin_right_mm

    # Centre the checkbox vertically within its row. Row height includes
    # the 2mm top + 2mm bottom padding; the checkbox itself is 4.5mm so
    # the half-gap is (row_height - checkbox_size) / 2.
    half_gap_mm = max(
        0.0, (LAYOUT.item_row_height_mm - LAYOUT.checkbox_size_mm) / 2.0
    )

    out: dict[str, dict[str, float]] = {}

    # The vertical band any given item occupies depends on its
    # POSITION in the rendered list, not on its index in ``items`` —
    # but with the contract above (filtered + sorted), the two are
    # identical. We iterate over the input list directly.
    for row_idx, item in enumerate(items):
        row_top_mm = items_top_mm + row_idx * LAYOUT.item_row_height_mm
        checkbox_top_mm = row_top_mm + half_gap_mm
        checkbox_left_mm = content_right_mm - LAYOUT.checkbox_size_mm

        bbox = {
            "x": checkbox_left_mm / page_w_mm,
            "y": checkbox_top_mm / page_h_mm,
            "w": LAYOUT.checkbox_size_mm / page_w_mm,
            "h": LAYOUT.checkbox_size_mm / page_h_mm,
        }
        out[str(item.template_item_id)] = bbox

    return out


__all__ = ["RoiInputItem", "compute_roi_map"]
