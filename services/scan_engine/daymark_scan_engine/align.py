"""Image de-skew + canonical-page warp for the Daymark scan pipeline (M7).

Given a phone photo of a printed page and the 4-corner pixel polygon of
its QR code (from :func:`daymark_scan_engine.qr.decode_qr`), this module
warps the photo into a canonical page-shaped JPEG so downstream
ROI lookups can use page-relative ``[0, 1]`` fractions emitted by
:func:`daymark_pdf_engine.roi.compute_roi_map` at render time.

We use a 4-point homography (``cv2.findHomography`` +
``cv2.warpPerspective``) rather than a 3-point affine. The QR polygon
captures the perspective tilt of a hand-held photo; affine would force
parallel lines and bake in skew.

Canonical page dimensions are hardcoded at 300 DPI:

* A4: 2480 × 3508 px (210 × 297 mm).
* Letter: 2550 × 3300 px (215.9 × 279.4 mm).

Canonical QR position MUST match the layout used by
``services/pdf_engine/daymark_pdf_engine/templates/page.html.j2`` +
``page.css`` — top-right block, 30 mm × 30 mm, sitting against the
right and top page margins. The constants below mirror
:mod:`daymark_pdf_engine.roi`'s frozen layout values exactly. A change
to ``page.css`` that moves the QR MUST be paired with an update here AND
a fixture-frozen test in ``test_align.py``.

The :mod:`cv2` and :mod:`numpy` imports are LAZY (inside the function
body). Same mock-seam pattern as :mod:`daymark_scan_engine.qr`.

EXIF orientation is intentionally ignored in M7 — phone photos that
arrive with a non-zero EXIF rotation tag are treated as if their pixel
buffer is the canonical orientation. Documented limitation; revisit
post-M7 if real-world traffic shows it matters.
"""

from __future__ import annotations

from .qr import ScanEngineError


# ---------------------------------------------------------------------------
# Lazy import seam
# ---------------------------------------------------------------------------


# Module-level caches for cv2/numpy. ``None`` until the first
# ``align_image`` call wires them in. Tests can preset these to mocks
# (e.g. ``patch("daymark_scan_engine.align.cv2", fake_cv2, create=True)``)
# and ``_ensure_cv2_np`` will return them as-is.
cv2 = None  # type: ignore[assignment]
np = None  # type: ignore[assignment]


def _ensure_cv2_np() -> tuple:
    """Return (cv2, numpy) — importing on first call, returning cached refs after.

    Looks up the module-level ``cv2`` / ``np`` attributes via
    ``globals()`` so test-time patches via ``unittest.mock.patch`` are
    honored (patches set the module attribute, not this function's
    local ``None`` literal at definition time).
    """

    g = globals()
    cv2_mod = g.get("cv2")
    np_mod = g.get("np")
    if cv2_mod is None:
        import cv2 as _cv2  # noqa: PLC0415 (intentional lazy import)

        cv2_mod = _cv2
        g["cv2"] = _cv2
    if np_mod is None:
        import numpy as _np  # noqa: PLC0415

        np_mod = _np
        g["np"] = _np
    return cv2_mod, np_mod


# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------


class AlignmentError(ScanEngineError):
    """Raised when image alignment fails.

    Covers degenerate polygons (fewer than 4 points, all 4 collinear,
    zero-area), OpenCV homography failures (lib returned ``None``), and
    any unexpected ``cv2`` exception during decode / warp / encode.
    Message preserves the immediate cause.
    """


# ---------------------------------------------------------------------------
# Canonical page dimensions @ 300 DPI — match pdf_engine renderer.
# ---------------------------------------------------------------------------


# Pixel dims for A4 + Letter at 300 DPI. Locked to match the
# ``compute_roi_map`` page-relative fractions: a fraction of ``0.5``
# along width must land at the same pixel column the renderer treated as
# the page midline.
_PAGE_DIMS_PX: dict[str, tuple[int, int]] = {
    "A4": (2480, 3508),
    "Letter": (2550, 3300),
}


# Page dimensions in mm — mirrored from
# ``daymark_pdf_engine.roi._PAPER_DIMS_MM`` (A4 = 210 × 297, Letter =
# 215.9 × 279.4). Hardcoded here rather than imported to keep
# scan_engine standalone (no circular dependency on pdf_engine).
_PAGE_DIMS_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "Letter": (215.9, 279.4),
}


# QR layout — the QR block sits flush in the top-right of the page,
# inside the right margin (16 mm), and top-aligned with the header band
# (top margin 18 mm). Block size is 30 mm × 30 mm per ``page.css``.
# These constants MUST match the renderer's actual placement; a drift
# breaks alignment.
_MARGIN_TOP_MM = 18.0
_MARGIN_RIGHT_MM = 16.0
_QR_SIZE_MM = 30.0


def _canonical_qr_corners_px(paper_size: str) -> list[tuple[float, float]]:
    """Compute the 4 canonical QR corner pixel coordinates for the page.

    The pyzbar polygon order is TL, TR, BR, BL. We emit the destination
    polygon in the SAME order so the ``cv2.findHomography`` call doesn't
    flip orientation.

    Args:
        paper_size: ``"A4"`` or ``"Letter"``.

    Returns:
        ``[(tl_x, tl_y), (tr_x, tr_y), (br_x, br_y), (bl_x, bl_y)]`` —
        4 corner pixel coords in TL/TR/BR/BL order.

    Raises:
        ValueError: ``paper_size`` not in ``{"A4", "Letter"}``.
    """

    if paper_size not in _PAGE_DIMS_PX:
        raise ValueError(
            f"unsupported paper_size {paper_size!r}; expected one of "
            f"{sorted(_PAGE_DIMS_PX)}"
        )

    page_w_px, page_h_px = _PAGE_DIMS_PX[paper_size]
    page_w_mm, page_h_mm = _PAGE_DIMS_MM[paper_size]

    # Convert mm offsets to pixels using the page's mm/px ratio.
    px_per_mm_x = page_w_px / page_w_mm
    px_per_mm_y = page_h_px / page_h_mm

    # QR block right edge: page_w - margin_right. Left edge: that minus
    # block size. Top edge: margin_top. Bottom edge: that plus block.
    right_px = (page_w_mm - _MARGIN_RIGHT_MM) * px_per_mm_x
    left_px = right_px - _QR_SIZE_MM * px_per_mm_x
    top_px = _MARGIN_TOP_MM * px_per_mm_y
    bottom_px = top_px + _QR_SIZE_MM * px_per_mm_y

    return [
        (left_px, top_px),     # TL
        (right_px, top_px),    # TR
        (right_px, bottom_px), # BR
        (left_px, bottom_px),  # BL
    ]


def align_image(
    image_bytes: bytes,
    qr_polygon: list[tuple[int, int]],
    *,
    paper_size: str = "A4",
) -> bytes:
    """Warp a page photo into a canonical page-sized JPEG.

    Computes a 4-point perspective transform from the QR's detected
    polygon to its known canonical position on the rendered page, then
    applies it via ``cv2.warpPerspective`` to produce a deskewed image
    of the size that :func:`daymark_pdf_engine.roi.compute_roi_map`
    expects.

    Args:
        image_bytes: Raw photo bytes (any format ``cv2.imdecode`` can
            read — JPEG, PNG, BMP, etc.).
        qr_polygon: 4 corner pixel coordinates from
            :func:`decode_qr`'s ``polygon`` field, in pyzbar's
            TL/TR/BR/BL order. Other lengths raise
            :class:`AlignmentError`.
        paper_size: ``"A4"`` (default) or ``"Letter"``. Drives the
            output canonical dimensions and the destination polygon.

    Returns:
        JPEG-encoded bytes of the canonical page image. Starts with the
        JPEG SOI magic ``\\xff\\xd8\\xff``. Output dimensions match
        ``_PAGE_DIMS_PX[paper_size]``.

    Raises:
        AlignmentError: Polygon has fewer than 4 points, ``cv2`` fails
            at any stage (decode / homography / warp / encode), or the
            destination paper_size is unknown.
    """

    if len(qr_polygon) != 4:
        raise AlignmentError(
            f"degenerate QR polygon: expected 4 points, got {len(qr_polygon)}"
        )

    # Lazy imports — mock seam for tests. We rebind to module-level
    # globals on first call so ``unittest.mock.patch`` against
    # ``daymark_scan_engine.align.cv2`` works as expected (patching
    # function-local names is impossible). After the first call cv2/np
    # are cached at the module level; subsequent calls reuse them.
    cv2, np = _ensure_cv2_np()

    # Decode the input photo. cv2.imdecode wants a numpy uint8 array
    # of bytes; we read with IMREAD_COLOR (drops alpha, returns BGR).
    try:
        buf = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception as exc:  # noqa: BLE001 — any cv2 fault is alignment failure
        raise AlignmentError(f"failed to decode input image: {exc}") from exc

    if img is None:
        # imdecode returns None on bad input rather than raising — handle
        # explicitly so the error message is actionable.
        raise AlignmentError("cv2.imdecode returned None (bad input bytes)")

    # Build source and destination point arrays for findHomography.
    # Both must be ``np.float32`` Nx1x2 OR Nx2 — we use Nx2 for
    # readability; cv2 broadcasts internally.
    try:
        src_pts = np.array(qr_polygon, dtype=np.float32)
        dst_pts = np.array(
            _canonical_qr_corners_px(paper_size),
            dtype=np.float32,
        )
    except ValueError as exc:
        # ValueError from the canonical helper (unsupported paper_size)
        # surfaces as AlignmentError — the orchestrator only reacts to
        # AlignmentError for this stage.
        raise AlignmentError(str(exc)) from exc

    # 4-point homography. ``method=0`` = least-squares (no RANSAC) —
    # we trust the 4 QR corners; outlier rejection isn't needed.
    try:
        h_matrix, _mask = cv2.findHomography(src_pts, dst_pts, method=0)
    except Exception as exc:  # noqa: BLE001
        raise AlignmentError(
            f"cv2.findHomography failed: {exc}"
        ) from exc

    if h_matrix is None:
        # findHomography returns None on degenerate input (e.g. all 4
        # source points collinear). Match the shape's intent.
        raise AlignmentError(
            "cv2.findHomography returned None — degenerate QR polygon"
        )

    # Warp into canonical page size.
    page_w_px, page_h_px = _PAGE_DIMS_PX[paper_size]
    try:
        warped = cv2.warpPerspective(
            img,
            h_matrix,
            (page_w_px, page_h_px),
        )
    except Exception as exc:  # noqa: BLE001
        raise AlignmentError(
            f"cv2.warpPerspective failed: {exc}"
        ) from exc

    # Encode as JPEG quality 90 — balance file size vs. downstream
    # classification clarity. ADR-043 mentions JPEG normalization at
    # ingest; we emit the same format here for consistency.
    try:
        ok, encoded = cv2.imencode(".jpg", warped, [cv2.IMWRITE_JPEG_QUALITY, 90])
    except Exception as exc:  # noqa: BLE001
        raise AlignmentError(f"cv2.imencode failed: {exc}") from exc

    if not ok:
        raise AlignmentError("cv2.imencode returned False")

    # ``encoded`` is a numpy array — convert to bytes for the public
    # surface. ``.tobytes()`` is a copy; output is independent of the
    # numpy buffer's lifetime.
    return bytes(encoded.tobytes())


__all__ = ["AlignmentError", "align_image"]
