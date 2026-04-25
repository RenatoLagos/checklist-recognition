"""Unit tests for ``daymark_scan_engine.orchestrator.process_scan``.

The orchestrator threads :func:`decode_qr` → :func:`align_image` →
:func:`classify_checkbox`. We mock those three at the orchestrator
module boundary so the tests exercise control flow only — never invoke
the real native libs.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from daymark_scan_engine import (
    AlignmentError,
    QRNotFoundError,
    RoiBoundsError,
    ScanResult,
    UnsupportedSchemaError,
    process_scan,
)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_process_scan_happy_with_two_rois() -> None:
    """All stages succeed → raw_cv populated for every ROI, no errors."""

    pid = "11111111-1111-1111-1111-111111111111"
    fake_qr_payload = {
        "v": 1,
        "pid": pid,
        "cd": 5,
        "polygon": [(10, 10), (20, 10), (20, 20), (10, 20)],
        "raw": "{...}",
    }

    classifications = iter([("filled", 0.95), ("empty", 0.92)])

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        return_value=fake_qr_payload,
    ), patch(
        "daymark_scan_engine.orchestrator.align_image",
        return_value=b"\xff\xd8\xff" + b"aligned-bytes",
    ), patch(
        "daymark_scan_engine.orchestrator.classify_checkbox",
        side_effect=lambda _img, _roi: next(classifications),
    ):
        result = process_scan(
            b"photo-bytes",
            roi_map={
                "item-a": {"x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1},
                "item-b": {"x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1},
            },
        )

    assert isinstance(result, ScanResult)
    assert result.decoded_pid == pid
    assert result.decoded_cd == 5
    assert result.aligned_image_bytes == b"\xff\xd8\xff" + b"aligned-bytes"
    assert result.raw_cv == {
        "item-a": {"value": "filled", "confidence": 0.95},
        "item-b": {"value": "empty", "confidence": 0.92},
    }
    assert result.errors == []


def test_process_scan_no_roi_map_skips_classification() -> None:
    """No roi_map supplied → align still runs, raw_cv stays empty."""

    pid = "22222222-2222-2222-2222-222222222222"
    fake_qr_payload = {
        "v": 1, "pid": pid, "cd": 3,
        "polygon": [(0, 0)] * 4, "raw": "{}",
    }

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        return_value=fake_qr_payload,
    ), patch(
        "daymark_scan_engine.orchestrator.align_image",
        return_value=b"\xff\xd8\xff" + b"img",
    ):
        result = process_scan(b"x")

    assert result.decoded_pid == pid
    assert result.aligned_image_bytes is not None
    assert result.raw_cv == {}
    assert result.errors == []


# ---------------------------------------------------------------------------
# Failure cases
# ---------------------------------------------------------------------------


def test_process_scan_qr_not_found() -> None:
    """decode_qr raising QRNotFoundError → errors=['qr_not_detected']."""

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        side_effect=QRNotFoundError("nada"),
    ):
        result = process_scan(b"x")

    assert result.decoded_pid is None
    assert result.decoded_cd is None
    assert result.aligned_image_bytes is None
    assert result.raw_cv == {}
    assert result.errors == ["qr_not_detected"]


def test_process_scan_unsupported_schema() -> None:
    """decode_qr raising UnsupportedSchemaError → errors=['unsupported_schema']."""

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        side_effect=UnsupportedSchemaError("v=2"),
    ):
        result = process_scan(b"x")

    assert result.errors == ["unsupported_schema"]
    assert result.decoded_pid is None


def test_process_scan_pid_mismatch() -> None:
    """expected_pid != decoded_pid → errors=['pid_mismatch'], no align run."""

    fake_qr_payload = {
        "v": 1,
        "pid": "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA".lower(),
        "cd": 1,
        "polygon": [(0, 0)] * 4,
        "raw": "{}",
    }

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        return_value=fake_qr_payload,
    ), patch(
        "daymark_scan_engine.orchestrator.align_image",
    ) as mock_align:
        result = process_scan(
            b"x",
            expected_pid="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        )

    # decoded values still surface for diagnostics.
    assert result.decoded_pid == fake_qr_payload["pid"]
    assert result.decoded_cd == 1
    assert result.aligned_image_bytes is None
    assert result.errors == ["pid_mismatch"]
    # align_image MUST NOT be called when pid mismatch is detected first.
    mock_align.assert_not_called()


def test_process_scan_alignment_failure() -> None:
    """align_image raising AlignmentError → errors=['alignment_failed']."""

    fake_qr_payload = {
        "v": 1,
        "pid": "33333333-3333-3333-3333-333333333333",
        "cd": 9,
        "polygon": [(0, 0)] * 4,
        "raw": "{}",
    }

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        return_value=fake_qr_payload,
    ), patch(
        "daymark_scan_engine.orchestrator.align_image",
        side_effect=AlignmentError("degenerate"),
    ), patch(
        "daymark_scan_engine.orchestrator.classify_checkbox",
    ) as mock_classify:
        result = process_scan(
            b"x",
            roi_map={"a": {"x": 0, "y": 0, "w": 0.1, "h": 0.1}},
        )

    assert result.decoded_pid == fake_qr_payload["pid"]
    assert result.aligned_image_bytes is None
    assert result.raw_cv == {}
    assert result.errors == ["alignment_failed"]
    mock_classify.assert_not_called()


def test_process_scan_per_roi_bounds_error_continues() -> None:
    """One ROI's RoiBoundsError doesn't kill the rest; other items still classified."""

    fake_qr_payload = {
        "v": 1,
        "pid": "44444444-4444-4444-4444-444444444444",
        "cd": 2,
        "polygon": [(0, 0)] * 4,
        "raw": "{}",
    }

    def fake_classify(_img: bytes, roi: dict) -> tuple[str, float]:
        # Item with x=0.99 + w=0.5 will fail validation before reaching
        # this stub — but we simulate the error here for the mock seam.
        if roi.get("x", 0) + roi.get("w", 0) > 1.0:
            raise RoiBoundsError(
                f"ROI extends past right edge: x+w={roi['x']+roi['w']}"
            )
        return ("filled", 0.85)

    with patch(
        "daymark_scan_engine.orchestrator.decode_qr",
        return_value=fake_qr_payload,
    ), patch(
        "daymark_scan_engine.orchestrator.align_image",
        return_value=b"\xff\xd8\xff" + b"aligned",
    ), patch(
        "daymark_scan_engine.orchestrator.classify_checkbox",
        side_effect=fake_classify,
    ):
        result = process_scan(
            b"x",
            roi_map={
                "good-item": {"x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1},
                "bad-item": {"x": 0.99, "y": 0.0, "w": 0.5, "h": 0.1},
                "another-good-item": {"x": 0.0, "y": 0.5, "w": 0.1, "h": 0.1},
            },
        )

    # Both good items processed.
    assert "good-item" in result.raw_cv
    assert "another-good-item" in result.raw_cv
    # Bad item missing from raw_cv.
    assert "bad-item" not in result.raw_cv
    # But its failure is recorded in errors.
    assert any("roi_bounds:bad-item" in e for e in result.errors), result.errors
    # Decoded pid + alignment all still present.
    assert result.decoded_pid == fake_qr_payload["pid"]
    assert result.aligned_image_bytes is not None
