"""Unit tests for ``daymark_scan_engine.qr.decode_qr``.

The :mod:`pyzbar` import inside ``decode_qr`` is the mock seam — every
test patches it so libzbar0 is never actually invoked. A real-decode
end-to-end test lives in the e2e fixture suite (``test_e2e.py``).
"""

from __future__ import annotations

import json
from collections import namedtuple
from unittest.mock import MagicMock, patch

import pytest

from daymark_scan_engine import (
    QRNotFoundError,
    ScanEngineError,
    UnsupportedSchemaError,
    decode_qr,
)


# pyzbar's polygon entries are namedtuples with ``.x``/``.y`` — emulate
# that shape so our normalization code (``int(p.x), int(p.y)``) hits the
# same access pattern the real lib exposes.
Point = namedtuple("Point", ["x", "y"])


def _fake_decoded(payload: dict | str | bytes, *, polygon: list | None = None) -> list:
    """Build a single-element fake pyzbar.decode() return list.

    ``payload`` may be a dict (will be JSON-serialized), a str (used
    as-is), or bytes (used as-is). ``polygon`` defaults to a 4-corner
    fake matching pyzbar's TL/TR/BR/BL order.
    """

    if isinstance(payload, dict):
        data = json.dumps(payload).encode("utf-8")
    elif isinstance(payload, str):
        data = payload.encode("utf-8")
    else:
        data = payload

    pts = polygon if polygon is not None else [
        Point(100, 100),
        Point(200, 100),
        Point(200, 200),
        Point(100, 200),
    ]

    obj = MagicMock()
    obj.data = data
    obj.polygon = pts
    return [obj]


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_decode_qr_happy_path() -> None:
    """A valid v1 payload returns the canonical dict shape."""

    pid = "11111111-1111-1111-1111-111111111111"
    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded({"v": 1, "pid": pid, "cd": 7})

    fake_pillow = MagicMock()
    fake_image = MagicMock()
    fake_pillow.open.return_value = fake_image

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        result = decode_qr(b"fake-image-bytes")

    assert result["v"] == 1
    assert result["pid"] == pid
    assert result["cd"] == 7
    assert isinstance(result["polygon"], list)
    assert len(result["polygon"]) == 4
    assert all(
        isinstance(pt, tuple) and len(pt) == 2 and all(isinstance(c, int) for c in pt)
        for pt in result["polygon"]
    )
    assert result["raw"] == json.dumps({"v": 1, "pid": pid, "cd": 7})


def test_decode_qr_polygon_shape_is_4_int_tuples() -> None:
    """Polygon is normalized from pyzbar Point namedtuples to (int, int)."""

    pid = "22222222-2222-2222-2222-222222222222"
    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded(
        {"v": 1, "pid": pid, "cd": 1},
        polygon=[Point(50.7, 60.2), Point(150, 60), Point(150, 160), Point(50, 160)],
    )

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        result = decode_qr(b"x")

    # ``int(50.7) == 50`` — truncation toward zero.
    assert result["polygon"][0] == (50, 60)
    assert result["polygon"][1] == (150, 60)
    assert result["polygon"][2] == (150, 160)
    assert result["polygon"][3] == (50, 160)


# ---------------------------------------------------------------------------
# Failure cases
# ---------------------------------------------------------------------------


def test_decode_qr_no_qr_raises() -> None:
    """pyzbar empty list → QRNotFoundError."""

    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = []

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        with pytest.raises(QRNotFoundError, match="no QR code detected"):
            decode_qr(b"x")


def test_decode_qr_unsupported_version_raises() -> None:
    """v != 1 → UnsupportedSchemaError."""

    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded(
        {"v": 2, "pid": "33333333-3333-3333-3333-333333333333", "cd": 1}
    )

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        with pytest.raises(UnsupportedSchemaError, match="unsupported QR schema version"):
            decode_qr(b"x")


def test_decode_qr_malformed_json_raises_schema_error() -> None:
    """Non-JSON QR payload → UnsupportedSchemaError (a ScanEngineError)."""

    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded("not-valid-json")

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        with pytest.raises(UnsupportedSchemaError, match="not valid JSON"):
            decode_qr(b"x")


def test_decode_qr_missing_cd_raises() -> None:
    """Required keys absent → UnsupportedSchemaError."""

    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded(
        {"v": 1, "pid": "44444444-4444-4444-4444-444444444444"}
        # cd missing.
    )

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        with pytest.raises(UnsupportedSchemaError, match="cd must be"):
            decode_qr(b"x")


def test_decode_qr_invalid_pid_raises() -> None:
    """Non-UUID pid → UnsupportedSchemaError."""

    fake_pyzbar = MagicMock()
    fake_pyzbar.decode.return_value = _fake_decoded(
        {"v": 1, "pid": "not-a-uuid", "cd": 5}
    )

    fake_pillow = MagicMock()
    fake_pillow.open.return_value = MagicMock()

    with patch("daymark_scan_engine.qr.pyzbar", fake_pyzbar, create=True), \
         patch("daymark_scan_engine.qr.Image", fake_pillow, create=True):
        with pytest.raises(UnsupportedSchemaError, match="not a valid UUID"):
            decode_qr(b"x")


def test_unsupported_schema_error_is_scan_engine_error() -> None:
    """UnsupportedSchemaError is a ScanEngineError subclass.

    Catches at the orchestrator boundary use ScanEngineError; this test
    locks the hierarchy so future refactors don't accidentally break it.
    """

    assert issubclass(UnsupportedSchemaError, ScanEngineError)
    assert issubclass(QRNotFoundError, ScanEngineError)
