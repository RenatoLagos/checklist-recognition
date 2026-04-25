"""Unit tests for ``daymark_scan_engine.checkbox.classify_checkbox``.

These tests use REAL :mod:`cv2` + :mod:`numpy` (the libs are already in
the container per Phase 1) but synthesize tiny in-memory PNG bytes so
the tests stay fast and deterministic. No filesystem fixtures needed.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from daymark_scan_engine import (
    RoiBoundsError,
    ScanEngineError,
    classify_checkbox,
)


# ---------------------------------------------------------------------------
# Helpers — synthesize a small PNG with a specified ROI dark-fill ratio.
# ---------------------------------------------------------------------------


def _make_image_with_roi(
    *,
    img_size: tuple[int, int] = (200, 200),
    roi_pixel_box: tuple[int, int, int, int] = (50, 50, 150, 150),
    roi_dark_fraction: float = 1.0,
) -> bytes:
    """Render a synthetic image with a controllable dark-fill in the ROI.

    The ROI pixel box MUST match the page-relative ``_ROI`` used by
    tests (default 50..150 / 50..150 on 200x200 = 0.25/0.25/0.5/0.5).

    To give Otsu a stable bimodal histogram even when the ROI itself
    is uniform, we always paint a small high-contrast pair (1 black px
    + 1 white px) inside the ROI. This adds at most 2 pixels of
    distortion to the dark_ratio (negligible on a 100x100 = 10000-pixel
    crop) and guarantees Otsu picks a sane threshold.

    Args:
        img_size: ``(H, W)`` of the image.
        roi_pixel_box: ``(x0, y0, x1, y1)`` of the ROI in pixels.
        roi_dark_fraction: Fraction of the ROI to paint black (rest white).

    Returns:
        PNG-encoded bytes ready for ``classify_checkbox``.
    """

    h, w = img_size
    img = np.full((h, w, 3), 255, dtype=np.uint8)

    x0, y0, x1, y1 = roi_pixel_box
    roi_h = y1 - y0

    # Paint ``roi_dark_fraction`` of the ROI black, top-down.
    dark_rows = int(roi_h * roi_dark_fraction)
    if dark_rows > 0:
        img[y0:y0 + dark_rows, x0:x1] = 0

    # Stabilize Otsu — always include at least 1 black + 1 white pixel
    # in the cropped region. Use the bottom-right corner of the ROI for
    # the white anchor (overwrite any existing black if needed) and the
    # top-left for a black anchor.
    img[y0, x0] = 0       # 1 black pixel
    img[y1 - 1, x1 - 1] = 255  # 1 white pixel

    ok, encoded = cv2.imencode(".png", img)
    assert ok, "synthesizer failed to encode test image"
    return bytes(encoded.tobytes())


# ROI corresponding exactly to the 50..150 / 50..150 box on a 200x200 image.
_ROI = {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}


# ---------------------------------------------------------------------------
# Classification tests
# ---------------------------------------------------------------------------


def test_classify_checkbox_filled() -> None:
    """ROI ~100% dark → 'filled' with high confidence."""

    img = _make_image_with_roi(roi_dark_fraction=1.0)
    value, confidence = classify_checkbox(img, _ROI)

    assert value == "filled"
    # 100% dark → 2*|1.0-0.5| = 1.0
    assert confidence == pytest.approx(1.0, abs=0.05)


def test_classify_checkbox_empty() -> None:
    """ROI ~0% dark → 'empty' with high confidence."""

    img = _make_image_with_roi(roi_dark_fraction=0.0)
    value, confidence = classify_checkbox(img, _ROI)

    assert value == "empty"
    # 0% dark → 2*|0.0-0.5| = 1.0 (Otsu on uniform white may classify
    # all-light, but the formula still computes confidence on the
    # binary count).
    assert confidence == pytest.approx(1.0, abs=0.05)


def test_classify_checkbox_ambiguous() -> None:
    """ROI ~20% dark → 'ambiguous' (between empty 0.10 and filled 0.30 thresholds).

    The 'ambiguous' band is small per ADR-045: between EMPTY_THRESHOLD
    (0.10) and FILLED_THRESHOLD (0.30). 20% dark is the midpoint and
    yields confidence = 2*|0.2-0.5| = 0.6.
    """

    img = _make_image_with_roi(roi_dark_fraction=0.20)
    value, confidence = classify_checkbox(img, _ROI)

    assert value == "ambiguous"
    # 20% dark → 2*|0.2-0.5| = 0.6
    assert confidence == pytest.approx(0.6, abs=0.10)


def test_classify_checkbox_confidence_curve_at_5_percent() -> None:
    """5% dark → 'empty', confidence ~0.90 per ADR-045 formula."""

    # Note: Otsu binarization may shift the dark_ratio slightly from
    # the synthetic input — what matters is the formula round-trip,
    # not exact pixel match. 5% paint → empty + ~0.90 confidence.
    img = _make_image_with_roi(roi_dark_fraction=0.05)
    value, confidence = classify_checkbox(img, _ROI)

    assert value == "empty"
    # 2 * |0.05 - 0.5| = 0.90
    assert confidence == pytest.approx(0.90, abs=0.10)


# ---------------------------------------------------------------------------
# Threshold env override
# ---------------------------------------------------------------------------


def test_classify_checkbox_env_override_changes_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raise FILLED threshold above the actual dark_ratio → 'ambiguous'."""

    # 35% dark — by default this is 'filled' (>0.30). Move filled
    # threshold to 0.50 → must reclassify as 'ambiguous'.
    img = _make_image_with_roi(roi_dark_fraction=0.35)

    # Sanity — default behavior under the SAME image bytes is 'filled'.
    monkeypatch.delenv("DAYMARK_SCAN_FILLED_THRESHOLD", raising=False)
    monkeypatch.delenv("DAYMARK_CHECKBOX_FILLED_THRESHOLD", raising=False)
    monkeypatch.delenv("DAYMARK_SCAN_EMPTY_THRESHOLD", raising=False)
    monkeypatch.delenv("DAYMARK_CHECKBOX_EMPTY_THRESHOLD", raising=False)
    default_value, _conf = classify_checkbox(img, _ROI)
    assert default_value == "filled"

    # Override and re-classify the SAME bytes.
    monkeypatch.setenv("DAYMARK_SCAN_FILLED_THRESHOLD", "0.50")
    monkeypatch.setenv("DAYMARK_SCAN_EMPTY_THRESHOLD", "0.10")
    overridden_value, _conf2 = classify_checkbox(img, _ROI)
    assert overridden_value == "ambiguous"


# ---------------------------------------------------------------------------
# ROI bounds validation
# ---------------------------------------------------------------------------


def test_classify_checkbox_roi_extends_past_right_edge() -> None:
    """x + w > 1 → RoiBoundsError."""

    img = _make_image_with_roi(roi_dark_fraction=0.5)
    bad_roi = {"x": 0.8, "y": 0.0, "w": 0.5, "h": 0.5}  # 0.8 + 0.5 = 1.3

    with pytest.raises(RoiBoundsError, match="extends past right edge"):
        classify_checkbox(img, bad_roi)


def test_classify_checkbox_roi_negative_width() -> None:
    """w <= 0 → RoiBoundsError."""

    img = _make_image_with_roi(roi_dark_fraction=0.5)
    bad_roi = {"x": 0.0, "y": 0.0, "w": -0.1, "h": 0.5}

    with pytest.raises(RoiBoundsError, match="ROI w out of"):
        classify_checkbox(img, bad_roi)


def test_classify_checkbox_roi_missing_keys() -> None:
    """ROI missing required keys → RoiBoundsError."""

    img = _make_image_with_roi(roi_dark_fraction=0.5)
    bad_roi = {"x": 0.0, "y": 0.0, "w": 0.5}  # h missing

    with pytest.raises(RoiBoundsError, match="missing required keys"):
        classify_checkbox(img, bad_roi)


def test_roi_bounds_error_is_scan_engine_error() -> None:
    """RoiBoundsError is a ScanEngineError subclass for orchestrator catch."""

    assert issubclass(RoiBoundsError, ScanEngineError)
