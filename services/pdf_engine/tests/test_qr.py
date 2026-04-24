"""Unit tests for the M6 QR payload + encoding helpers.

Covers specs #470 (payload format), #471 (qr encoding), #475 (payload
size guard), #476 (schema stability / frozen bytes), and ADR-030/031.

Most tests are pure — no ``qrcode`` lib touched. The ONE smoke test
at the bottom (``test_encode_qr_png_real_library``) exercises real
qrcode to keep the PNG-magic-bytes guarantee honest (design
testing-plan-a — single smoke boundary).
"""

from __future__ import annotations

import base64
import json

import pytest

from daymark_pdf_engine.qr import (
    build_qr_payload,
    check_payload_size,
    encode_qr_png,
    qr_data_uri,
)


# ----- Frozen byte fixture ----------------------------------------------
# Re-computed at APPLY time via:
#   python -c "import json; print(json.dumps({'v':1,'pid':'00000000-0000-0000-0000-000000000001','cd':5}))"
# Output: {"v": 1, "pid": "00000000-0000-0000-0000-000000000001", "cd": 5}
# Spec #476 + ADR-030: LOCKED byte-for-byte. If this changes, a schema
# migration is required (bump ``v`` and ship a matching M7 scanner).
FROZEN_UUID = "00000000-0000-0000-0000-000000000001"
FROZEN_BYTES = b'{"v": 1, "pid": "00000000-0000-0000-0000-000000000001", "cd": 5}'


# ----- build_qr_payload -------------------------------------------------


def test_build_qr_payload_shape() -> None:
    """Payload shape + key ORDER is locked by ADR-030.

    Python 3.7+ dicts preserve insertion order; serialization downstream
    depends on v → pid → cd exactly. Any refactor that sorts or
    re-orders keys will trip this test before it reaches the frozen-byte
    fixture below.
    """

    payload = build_qr_payload(page_id=FROZEN_UUID, challenge_day=5)

    assert list(payload.keys()) == ["v", "pid", "cd"]
    assert payload["v"] == 1
    assert isinstance(payload["v"], int)
    assert payload["pid"] == FROZEN_UUID
    assert isinstance(payload["pid"], str)
    assert payload["cd"] == 5
    assert isinstance(payload["cd"], int)


# ----- check_payload_size -----------------------------------------------


def test_check_payload_size_under_limit() -> None:
    """A realistic v1 payload serializes to ~65 bytes — well under 200."""

    payload_json = json.dumps(build_qr_payload(page_id=FROZEN_UUID, challenge_day=42))
    # Should not raise.
    check_payload_size(payload_json)


def test_check_payload_size_over_limit() -> None:
    """Oversize input raises ValueError with byte-count in the message."""

    oversized = "x" * 201

    with pytest.raises(ValueError, match="exceeds 200-byte ceiling"):
        check_payload_size(oversized)


# ----- encode_qr_png ----------------------------------------------------


def test_encode_qr_png_magic_bytes() -> None:
    """Spec #471 — output starts with the 4-byte PNG signature."""

    payload = build_qr_payload(page_id=FROZEN_UUID, challenge_day=1)
    png = encode_qr_png(payload)

    assert png.startswith(b"\x89PNG"), f"unexpected prefix: {png[:8]!r}"


def test_encode_qr_png_nonzero_length() -> None:
    """Sanity — a v1 payload at box_size=10 yields at least ~500 bytes."""

    payload = build_qr_payload(page_id=FROZEN_UUID, challenge_day=1)
    png = encode_qr_png(payload)

    assert len(png) > 100, f"suspiciously small PNG: {len(png)} bytes"


# ----- qr_data_uri ------------------------------------------------------


def test_qr_data_uri_format() -> None:
    """Prefix is fixed; body is valid base64 that round-trips to input."""

    # Small fake PNG blob — data URI wrapping is independent of content.
    fake_png = b"\x89PNG\r\n\x1a\n" + b"fake_body_bytes"
    uri = qr_data_uri(fake_png)

    assert uri.startswith("data:image/png;base64,")

    # Body must decode back to the exact bytes we passed in — guards
    # against accidental url-safe base64 or stray whitespace.
    b64_body = uri[len("data:image/png;base64,") :]
    assert base64.b64decode(b64_body) == fake_png


# ----- schema-stability frozen bytes ------------------------------------


def test_schema_stability_frozen_bytes() -> None:
    """ADR-030 LOCKED schema — byte-for-byte stable across runs.

    If this test fails, the payload schema has drifted. DO NOT re-compute
    FROZEN_BYTES to make this pass. Instead, bump ``v`` in the payload,
    author a new ADR superseding ADR-030, and coordinate with M7 scanner
    to accept both versions (or publish a migration path).
    """

    payload = build_qr_payload(page_id=FROZEN_UUID, challenge_day=5)
    serialized = json.dumps(payload).encode("utf-8")

    assert serialized == FROZEN_BYTES, (
        f"schema drift detected:\n"
        f"  got:      {serialized!r}\n"
        f"  expected: {FROZEN_BYTES!r}\n"
        f"This means the payload shape or json.dumps separators changed. "
        f"See ADR-030."
    )


# ----- real qrcode smoke (single allowed non-mocked test) ---------------


def test_encode_qr_png_real_library() -> None:
    """Smoke — exercises the real ``qrcode`` lib end-to-end.

    Per design testing-plan-a this is the ONE non-mocked test in the
    pdf_engine suite; router tests mock at the ``encode_qr_png``
    boundary (spec #479). Asserts magic bytes + non-trivial size to keep
    the PNG-validity contract honest without a pyzbar decode.
    """

    payload = build_qr_payload(page_id=FROZEN_UUID, challenge_day=7)
    png = encode_qr_png(payload)

    assert png.startswith(b"\x89PNG")
    assert len(png) > 500, f"PNG too small: {len(png)} bytes"
