"""Pure-function tests for ``compute_roi_map`` (M7 / ADR-041).

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** every
item is a checkbox; the type-filter contract from M7 is gone, so the
function emits a bbox for every entry in the input list. Tests still
check determinism and the layout-position contract (later rows sit
further down the page).

Locks two contracts:

1. **Determinism**: same inputs produce byte-identical bboxes. The
   scan_engine relies on this when re-rendering after a template edit
   doesn't change item positions.
2. **Position monotonicity**: later rows sit further down the page than
   earlier ones — the rendered PDF and the bbox map agree on
   geometry.

Bbox values are not byte-pinned to a fixture file — the layout
constants in ``roi.py`` are explicitly the source of truth, and a
fixture would just duplicate them. Instead the assertions check the
SHAPE (keys present, ranges in [0, 1], monotonic y-offset across rows)
that any sane checkbox bbox must satisfy.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from daymark_pdf_engine.roi import RoiInputItem, compute_roi_map


def test_compute_roi_map_emits_bbox_per_item() -> None:
    """Every input item produces a checkbox bbox (post-M7 polish)."""

    a, b, c = uuid4(), uuid4(), uuid4()
    items = [
        RoiInputItem(template_item_id=a, position_index=0),
        RoiInputItem(template_item_id=b, position_index=1),
        RoiInputItem(template_item_id=c, position_index=2),
    ]

    out = compute_roi_map(items, paper_size="A4")

    assert set(out.keys()) == {str(a), str(b), str(c)}
    for bbox in out.values():
        assert set(bbox.keys()) == {"x", "y", "w", "h"}
        for v in bbox.values():
            assert 0.0 < v < 1.0, f"bbox value {v!r} outside (0, 1)"


def test_compute_roi_map_deterministic() -> None:
    """Same inputs produce byte-identical output across calls."""

    bid = uuid4()
    items = [
        RoiInputItem(template_item_id=bid, position_index=0),
    ]
    a = compute_roi_map(items, paper_size="A4")
    b = compute_roi_map(items, paper_size="A4")
    assert a == b


def test_compute_roi_map_y_increases_per_row() -> None:
    """Later rows sit further down the page than earlier ones.

    Catches a regression where ``position_index`` is ignored or the
    iteration order goes backwards — both would silently mis-place
    every checkbox.
    """

    ids = [uuid4() for _ in range(3)]
    items = [
        RoiInputItem(template_item_id=ids[i], position_index=i)
        for i in range(3)
    ]

    out = compute_roi_map(items, paper_size="A4")

    y_values = [out[str(ids[i])]["y"] for i in range(3)]
    assert y_values[0] < y_values[1] < y_values[2]


def test_compute_roi_map_paper_size_letter_changes_dimensions() -> None:
    """Letter paper produces different (paper-relative) bboxes than A4.

    The widths / heights are fractions of the page in mm; A4 (210x297)
    and Letter (215.9x279.4) differ enough that the same checkbox row
    yields different fractional values.
    """

    bid = uuid4()
    items = [
        RoiInputItem(template_item_id=bid, position_index=0),
    ]
    a4 = compute_roi_map(items, paper_size="A4")
    letter = compute_roi_map(items, paper_size="Letter")
    assert a4 != letter


def test_compute_roi_map_unknown_paper_size_raises() -> None:
    """An unknown ``paper_size`` raises ValueError, not silently defaults."""

    bid = uuid4()
    items = [
        RoiInputItem(template_item_id=bid, position_index=0),
    ]
    with pytest.raises(ValueError):
        compute_roi_map(items, paper_size="Tabloid")


def test_compute_roi_map_empty_input() -> None:
    """Empty input produces empty output (no spurious entries)."""

    assert compute_roi_map([], paper_size="A4") == {}


def test_compute_roi_map_accepts_str_or_uuid_id() -> None:
    """The output key is always the string form, regardless of input type."""

    uid = uuid4()
    out_uuid = compute_roi_map(
        [RoiInputItem(template_item_id=uid, position_index=0)],
        paper_size="A4",
    )
    out_str = compute_roi_map(
        [RoiInputItem(template_item_id=str(uid), position_index=0)],
        paper_size="A4",
    )
    assert out_uuid == out_str
    assert str(uid) in out_uuid
