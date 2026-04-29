"""Per-checkbox ternary classification for the Daymark scan pipeline (M7).

.. deprecated:: M7-Path-C
    The classical OpenCV/Otsu classifier proved fragile under real-world
    photo conditions (uneven lighting, ink bleed, X marks vs scribbles)
    and has been superseded by :func:`daymark_scan_engine.vlm.classify_via_vlm`,
    which sends the whole page image to Anthropic Claude Haiku 4.5
    vision and gets calibrated per-item booleans back. This module is
    kept as dead code for two reasons: (1) we may want to fall back to
    it for cost-sensitive bulk paths in the future, and (2) the unit
    tests under ``services/scan_engine/tests/test_checkbox.py`` exercise
    pure-Python ROI math that's worth keeping green as a regression
    fence. The ``scan_processor.py`` BG task no longer calls
    :func:`classify_checkbox` — the VLM path is the only live route.

Given an aligned page image (output of :func:`daymark_scan_engine.align.align_image`)
and a single ROI bbox in page-relative ``[0, 1]`` fractions (output of
:func:`daymark_pdf_engine.roi.compute_roi_map`), this module crops the
checkbox region, binarizes it via Otsu's method, and classifies the
result as ``"filled"``, ``"empty"``, or ``"ambiguous"`` based on the
fraction of dark pixels.

Classification thresholds (ADR-045):

* ``dark_ratio > FILLED_THRESHOLD`` (default ``0.30``) → ``"filled"``.
* ``dark_ratio < EMPTY_THRESHOLD`` (default ``0.10``) → ``"empty"``.
* otherwise → ``"ambiguous"`` (user reviews manually in the M7 UI).

Confidence (ADR-045):

    confidence = clip(2 * |dark_ratio - 0.5|, 0.0, 1.0)

So 50% dark → ``0.0`` confidence (genuinely ambiguous); 5% or 95% dark
→ ``0.9``. The orchestrator surfaces ``confidence`` to the API layer so
the review screen can sort items by lowest-confidence-first.

Thresholds are env-tunable and re-read on every classify call (NOT
cached at module import) so tests can ``monkeypatch.setenv`` and
exercise the override path without needing to reload the module.

The :mod:`cv2` and :mod:`numpy` imports are LAZY (inside the function
body). Same mock-seam pattern as :mod:`daymark_scan_engine.qr`.
"""

from __future__ import annotations

import os
from typing import Literal

from .qr import ScanEngineError


# ---------------------------------------------------------------------------
# Lazy import seam (cv2 + numpy)
# ---------------------------------------------------------------------------


# Same pattern as ``daymark_scan_engine.align`` — module-level
# attributes that ``unittest.mock.patch`` can target by name. ``None``
# until the first call wires them in.
cv2 = None  # type: ignore[assignment]
np = None  # type: ignore[assignment]


def _ensure_cv2_np() -> tuple:
    """Return (cv2, numpy) — importing on first call, returning cached refs after."""

    g = globals()
    cv2_mod = g.get("cv2")
    np_mod = g.get("np")
    if cv2_mod is None:
        import cv2 as _cv2  # noqa: PLC0415

        cv2_mod = _cv2
        g["cv2"] = _cv2
    if np_mod is None:
        import numpy as _np  # noqa: PLC0415

        np_mod = _np
        g["np"] = _np
    return cv2_mod, np_mod


# ---------------------------------------------------------------------------
# Exception + literal type
# ---------------------------------------------------------------------------


class RoiBoundsError(ScanEngineError):
    """Raised when the supplied ROI is outside the ``[0, 1]`` page fraction.

    Specifically:

    * ``x``, ``y``, ``w``, or ``h`` not in ``[0, 1]``.
    * ``x + w > 1`` or ``y + h > 1`` (ROI extends past page).
    * ``w <= 0`` or ``h <= 0`` (zero/negative dimensions).
    * Required keys missing from the ROI dict.

    The orchestrator records this as a per-item error in
    ``ScanResult.errors`` but continues processing other items.
    """


# Public alias for the classification label. Re-exported by the package.
ClassifiedValue = Literal["filled", "empty", "ambiguous"]


# ---------------------------------------------------------------------------
# Threshold lookup — env-overridable, re-read on every call.
# ---------------------------------------------------------------------------


# Defaults from ADR-045. The env var names match the spec
# (``DAYMARK_SCAN_FILLED_THRESHOLD`` / ``..._EMPTY_THRESHOLD``); shorter
# aliases ``DAYMARK_CHECKBOX_FILLED_THRESHOLD`` /
# ``DAYMARK_CHECKBOX_EMPTY_THRESHOLD`` are accepted as fallbacks for
# operator convenience. The longer names win when both are set.
_DEFAULT_FILLED_THRESHOLD = 0.30
_DEFAULT_EMPTY_THRESHOLD = 0.10


def _get_thresholds() -> tuple[float, float]:
    """Return ``(filled_threshold, empty_threshold)`` from env or defaults.

    Re-reads ``os.environ`` on every call so tests can flip thresholds
    via ``monkeypatch.setenv`` and observe the change without module
    reloading.
    """

    filled = float(
        os.environ.get(
            "DAYMARK_SCAN_FILLED_THRESHOLD",
            os.environ.get(
                "DAYMARK_CHECKBOX_FILLED_THRESHOLD",
                str(_DEFAULT_FILLED_THRESHOLD),
            ),
        )
    )
    empty = float(
        os.environ.get(
            "DAYMARK_SCAN_EMPTY_THRESHOLD",
            os.environ.get(
                "DAYMARK_CHECKBOX_EMPTY_THRESHOLD",
                str(_DEFAULT_EMPTY_THRESHOLD),
            ),
        )
    )
    return filled, empty


def _validate_roi(roi: dict[str, float]) -> tuple[float, float, float, float]:
    """Validate ROI dict shape + bounds; return ``(x, y, w, h)`` floats.

    Helper extracted from :func:`classify_checkbox` so the validation
    rules are testable in isolation and the public function stays
    focused on the CV pipeline.
    """

    required = {"x", "y", "w", "h"}
    missing = required - set(roi)
    if missing:
        raise RoiBoundsError(
            f"ROI missing required keys: {sorted(missing)}"
        )

    try:
        x = float(roi["x"])
        y = float(roi["y"])
        w = float(roi["w"])
        h = float(roi["h"])
    except (TypeError, ValueError) as exc:
        raise RoiBoundsError(
            f"ROI values must be numeric: {roi!r}"
        ) from exc

    # Per-axis range checks.
    if not (0.0 <= x <= 1.0):
        raise RoiBoundsError(f"ROI x out of [0,1]: {x}")
    if not (0.0 <= y <= 1.0):
        raise RoiBoundsError(f"ROI y out of [0,1]: {y}")
    if w <= 0.0 or w > 1.0:
        raise RoiBoundsError(f"ROI w out of (0,1]: {w}")
    if h <= 0.0 or h > 1.0:
        raise RoiBoundsError(f"ROI h out of (0,1]: {h}")

    # Composite bound check — ROI must stay inside the page.
    # Use a small epsilon to absorb floating-point round-trip noise.
    epsilon = 1e-6
    if x + w > 1.0 + epsilon:
        raise RoiBoundsError(
            f"ROI extends past right edge: x+w={x + w} > 1.0"
        )
    if y + h > 1.0 + epsilon:
        raise RoiBoundsError(
            f"ROI extends past bottom edge: y+h={y + h} > 1.0"
        )

    return x, y, w, h


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_checkbox(
    image_bytes: bytes,
    roi: dict[str, float],
) -> tuple[ClassifiedValue, float]:
    """Classify a single checkbox as filled / empty / ambiguous.

    Workflow:

    1. Decode ``image_bytes`` via ``cv2.imdecode`` (BGR uint8 array).
    2. Crop the ROI in pixel coordinates derived from the page-relative
       fractions.
    3. Convert crop to grayscale.
    4. Binarize via Otsu's threshold (``cv2.THRESH_BINARY +
       cv2.THRESH_OTSU``).
    5. Compute ``dark_ratio = (binary == 0).sum() / binary.size``.
    6. Map to label + confidence via thresholds + the ADR-045 formula.

    Args:
        image_bytes: Aligned page image bytes (typically JPEG from
            :func:`align_image`). Any format ``cv2.imdecode`` reads.
        roi: ``{"x": float, "y": float, "w": float, "h": float}``,
            page-relative fractions in ``[0, 1]``. Must satisfy
            ``x + w <= 1`` and ``y + h <= 1``.

    Returns:
        ``(value, confidence)``. ``value`` is one of ``"filled"``,
        ``"empty"``, ``"ambiguous"``. ``confidence`` is in ``[0.0, 1.0]``
        per the ADR-045 formula.

    Raises:
        RoiBoundsError: ROI dict shape or bounds invalid.
        ScanEngineError: ``cv2`` failed to decode the image (rare —
            indicates a bug in the alignment stage upstream).
    """

    # Validate ROI first — cheap, no native lib touched.
    x, y, w, h = _validate_roi(roi)

    # Lazy imports — mock seam for tests. ``_ensure_cv2_np`` reads
    # module-level globals so ``patch("daymark_scan_engine.checkbox.cv2", ...)``
    # in tests works.
    cv2, np = _ensure_cv2_np()

    # Decode the aligned image. ``cv2.IMREAD_COLOR`` returns BGR uint8.
    buf = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None:
        raise ScanEngineError(
            "cv2.imdecode returned None — failed to decode aligned image"
        )

    # Image dimensions: cv2 uses (rows, cols, channels) = (H, W, C).
    img_h, img_w = img.shape[:2]

    # Convert page-relative fractions to pixel coordinates. Use int()
    # (truncate toward zero) for upper bounds so we never index past
    # the array; clamp to image dims as a belt-and-braces safety net.
    x0 = max(0, int(x * img_w))
    y0 = max(0, int(y * img_h))
    x1 = min(img_w, int((x + w) * img_w))
    y1 = min(img_h, int((y + h) * img_h))

    # Degenerate crop — sub-pixel ROI on a tiny image. Treat as
    # ambiguous with zero confidence rather than crashing.
    if x1 <= x0 or y1 <= y0:
        return ("ambiguous", 0.0)

    # Crop. cv2 uses ``[y0:y1, x0:x1]`` because it's row-major.
    crop = img[y0:y1, x0:x1]

    # Grayscale. cv2's default decode is BGR (NOT RGB) — convert with
    # COLOR_BGR2GRAY, NOT COLOR_RGB2GRAY.
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

    # Otsu threshold. ``thresh=0`` is a placeholder; OTSU computes the
    # actual cut. Output ``binary`` is uint8 with values 0 (dark) or
    # 255 (light).
    _thresh_val, binary = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )

    # Dark-pixel ratio. ``binary.size`` is total pixels (rows × cols).
    # Cast to float in case numpy returns a numpy scalar — keeps the
    # public surface plain Python.
    dark_pixels = int((binary == 0).sum())
    dark_ratio = dark_pixels / float(binary.size) if binary.size else 0.0

    # Threshold lookup — fresh on every call (env-tunable).
    filled_threshold, empty_threshold = _get_thresholds()

    if dark_ratio > filled_threshold:
        value: ClassifiedValue = "filled"
    elif dark_ratio < empty_threshold:
        value = "empty"
    else:
        value = "ambiguous"

    # Confidence formula — ADR-045. ``2 * |dark_ratio - 0.5|`` clipped
    # to ``[0, 1]``. The clip is paranoia: ``2 * 0.5 = 1.0`` is the
    # max naturally, but float jitter near the bounds could cross.
    confidence = max(0.0, min(1.0, 2.0 * abs(dark_ratio - 0.5)))

    return (value, confidence)


__all__ = ["RoiBoundsError", "ClassifiedValue", "classify_checkbox"]
