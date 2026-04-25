"""Unit tests for ``daymark_scan_engine.align.align_image``.

The :mod:`cv2` and :mod:`numpy` imports inside ``align_image`` are the
mock seam — every test here patches them to avoid invoking native
OpenCV. End-to-end alignment with real cv2 lives in ``test_e2e.py``.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from daymark_scan_engine import AlignmentError, align_image


def _valid_polygon() -> list[tuple[int, int]]:
    """A non-degenerate 4-point polygon for happy-path tests."""

    return [(100, 100), (200, 100), (200, 200), (100, 200)]


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_align_image_happy_returns_jpeg_bytes() -> None:
    """Mocked cv2 round-trip returns JPEG-magic-byte output."""

    fake_cv2 = MagicMock()
    fake_np = MagicMock()

    # imdecode returns a "decoded" image MagicMock.
    fake_img = MagicMock()
    fake_img.shape = (3500, 2480, 3)  # (H, W, C) — A4 dims
    fake_cv2.imdecode.return_value = fake_img

    # findHomography returns (matrix, mask).
    fake_cv2.findHomography.return_value = (MagicMock(name="H"), MagicMock(name="mask"))

    # warpPerspective returns the warped image.
    fake_warped = MagicMock()
    fake_cv2.warpPerspective.return_value = fake_warped

    # imencode returns (ok, encoded_array). The encoded array's
    # ``.tobytes()`` returns JPEG SOI bytes.
    fake_encoded = MagicMock()
    fake_encoded.tobytes.return_value = b"\xff\xd8\xff" + b"jpeg-body-here"
    fake_cv2.imencode.return_value = (True, fake_encoded)

    # cv2 constants the function uses — return whatever sentinel.
    fake_cv2.IMREAD_COLOR = 1
    fake_cv2.IMWRITE_JPEG_QUALITY = 1

    # numpy: just need np.frombuffer + np.uint8 + np.float32 + np.array
    # to behave like sentinels. The mock auto-creates MagicMock for any
    # attribute access.
    fake_np.uint8 = "uint8"
    fake_np.float32 = "float32"
    fake_np.frombuffer.return_value = MagicMock()
    fake_np.array.return_value = MagicMock()

    with patch("daymark_scan_engine.align.cv2", fake_cv2, create=True), \
         patch("daymark_scan_engine.align.np", fake_np, create=True):
        out = align_image(b"some-image-bytes", _valid_polygon())

    assert out.startswith(b"\xff\xd8\xff"), f"missing JPEG SOI: {out[:8]!r}"
    fake_cv2.findHomography.assert_called_once()
    fake_cv2.warpPerspective.assert_called_once()
    fake_cv2.imencode.assert_called_once()


def test_align_image_letter_paper_size() -> None:
    """paper_size='Letter' threads through without error."""

    fake_cv2 = MagicMock()
    fake_np = MagicMock()

    fake_img = MagicMock()
    fake_img.shape = (3300, 2550, 3)  # Letter dims
    fake_cv2.imdecode.return_value = fake_img
    fake_cv2.findHomography.return_value = (MagicMock(), MagicMock())
    fake_cv2.warpPerspective.return_value = MagicMock()
    fake_encoded = MagicMock()
    fake_encoded.tobytes.return_value = b"\xff\xd8\xff" + b"letter"
    fake_cv2.imencode.return_value = (True, fake_encoded)

    fake_cv2.IMREAD_COLOR = 1
    fake_cv2.IMWRITE_JPEG_QUALITY = 1

    fake_np.uint8 = "uint8"
    fake_np.float32 = "float32"

    with patch("daymark_scan_engine.align.cv2", fake_cv2, create=True), \
         patch("daymark_scan_engine.align.np", fake_np, create=True):
        out = align_image(b"x", _valid_polygon(), paper_size="Letter")

    assert out.startswith(b"\xff\xd8\xff")
    # warpPerspective called with letter dims (2550, 3300).
    args, _kwargs = fake_cv2.warpPerspective.call_args
    assert args[2] == (2550, 3300)


# ---------------------------------------------------------------------------
# Failure cases
# ---------------------------------------------------------------------------


def test_align_image_short_polygon_raises() -> None:
    """Polygon with < 4 points → AlignmentError, no cv2 invoked."""

    with pytest.raises(AlignmentError, match="degenerate QR polygon"):
        align_image(b"x", [(0, 0), (1, 1), (2, 2)])  # only 3 points


def test_align_image_imdecode_returns_none_raises() -> None:
    """cv2.imdecode → None signals bad input bytes; raise AlignmentError."""

    fake_cv2 = MagicMock()
    fake_np = MagicMock()
    fake_cv2.imdecode.return_value = None
    fake_cv2.IMREAD_COLOR = 1
    fake_np.uint8 = "uint8"

    with patch("daymark_scan_engine.align.cv2", fake_cv2, create=True), \
         patch("daymark_scan_engine.align.np", fake_np, create=True):
        with pytest.raises(AlignmentError, match="returned None"):
            align_image(b"x", _valid_polygon())


def test_align_image_warp_failure_raises() -> None:
    """cv2.warpPerspective raising surfaces as AlignmentError."""

    fake_cv2 = MagicMock()
    fake_np = MagicMock()

    fake_cv2.imdecode.return_value = MagicMock()
    fake_cv2.findHomography.return_value = (MagicMock(), MagicMock())
    fake_cv2.warpPerspective.side_effect = RuntimeError("cv2 internal error")

    fake_cv2.IMREAD_COLOR = 1
    fake_np.uint8 = "uint8"
    fake_np.float32 = "float32"

    with patch("daymark_scan_engine.align.cv2", fake_cv2, create=True), \
         patch("daymark_scan_engine.align.np", fake_np, create=True):
        with pytest.raises(AlignmentError, match="warpPerspective failed"):
            align_image(b"x", _valid_polygon())


def test_align_image_findhomography_returns_none_raises() -> None:
    """findHomography returning None (degenerate input) → AlignmentError."""

    fake_cv2 = MagicMock()
    fake_np = MagicMock()

    fake_cv2.imdecode.return_value = MagicMock()
    fake_cv2.findHomography.return_value = (None, None)
    fake_cv2.IMREAD_COLOR = 1
    fake_np.uint8 = "uint8"
    fake_np.float32 = "float32"

    with patch("daymark_scan_engine.align.cv2", fake_cv2, create=True), \
         patch("daymark_scan_engine.align.np", fake_np, create=True):
        with pytest.raises(AlignmentError, match="findHomography returned None"):
            align_image(b"x", _valid_polygon())
