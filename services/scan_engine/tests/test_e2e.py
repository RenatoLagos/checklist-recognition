"""End-to-end fixture tests for the scan_engine pipeline.

Per spec ``sdd/scan-pipeline/spec/testing-b``: the M7 archive should
ship 2 e2e tests using REAL fixture images (no mocks), exercising
``decode_qr`` → ``align_image`` → ``classify_checkbox`` against
known photo-quality inputs.

These are SKIPPED in Phase 2 because building the fixtures requires:

1. Rendering a real PDF via ``daymark_pdf_engine`` (M5/M6 path).
2. Rasterizing PDF page 1 to a JPEG via Pillow (or similar).
3. (Optional) Light noise / rotation to mimic a phone photo.
4. Committing the JPEG to ``services/scan_engine/tests/fixtures/``.

Phase 3 (API endpoints + BackgroundTasks) and Phase 4 (web verify +
archive) are the natural homes for that fixture pipeline — Phase 2's
goal here is the pure CV body + mocked tests. We leave the test
scaffolding in place so Phase 3 can flip the skip and add ``fixtures/``
without restructuring this file.
"""

from __future__ import annotations

from pathlib import Path

import pytest


_FIXTURE_DIR = Path(__file__).parent / "fixtures"
_HAPPY_FIXTURE = _FIXTURE_DIR / "scan_real_a.jpg"
_NO_QR_FIXTURE = _FIXTURE_DIR / "scan_no_qr.jpg"


pytestmark = pytest.mark.slow


@pytest.mark.skipif(
    not _HAPPY_FIXTURE.exists(),
    reason="fixture scan_real_a.jpg not committed yet — Phase 3+ deliverable",
)
def test_e2e_happy_pipeline() -> None:
    """Full pipeline against a real fixture image.

    Asserts decode_qr returns a v=1 payload, align_image yields JPEG
    bytes, and classify_checkbox returns ternary labels for each ROI
    on the fixture page.

    SKIPPED until the fixture image is committed (Phase 3+).
    """

    from daymark_scan_engine import (
        align_image,
        classify_checkbox,
        decode_qr,
    )

    image_bytes = _HAPPY_FIXTURE.read_bytes()
    qr = decode_qr(image_bytes)
    assert qr["v"] == 1
    assert isinstance(qr["pid"], str)
    assert isinstance(qr["cd"], int)

    aligned = align_image(image_bytes, qr["polygon"])
    assert aligned.startswith(b"\xff\xd8\xff")

    # Spot-check one ROI from the canonical layout — top-right
    # quadrant where checkboxes live.
    sample_roi = {"x": 0.85, "y": 0.20, "w": 0.05, "h": 0.05}
    value, confidence = classify_checkbox(aligned, sample_roi)
    assert value in {"filled", "empty", "ambiguous"}
    assert 0.0 <= confidence <= 1.0


@pytest.mark.skipif(
    not _NO_QR_FIXTURE.exists(),
    reason="fixture scan_no_qr.jpg not committed yet — Phase 3+ deliverable",
)
def test_e2e_no_qr_returns_failure() -> None:
    """Image without a QR → process_scan errors with qr_not_detected.

    SKIPPED until the fixture image is committed (Phase 3+).
    """

    from daymark_scan_engine import process_scan

    image_bytes = _NO_QR_FIXTURE.read_bytes()
    result = process_scan(image_bytes)
    assert result.errors == ["qr_not_detected"]
    assert result.decoded_pid is None
