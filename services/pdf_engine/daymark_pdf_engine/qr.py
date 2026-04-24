"""QR payload + PNG encoding helpers for the Daymark printable page (M6).

This module locks the v1 QR payload schema — the CONTRACT between M6
(embedding) and M7 (scanning). Byte-stability is load-bearing: scanners
cache parse logic against the exact shape emitted here.

Payload v1 (ADR-030, LOCKED):

    {"v": 1, "pid": "<page_instance UUID>", "cd": <challenge_day int>}

Serialization rules:

* Keys are constructed in insertion order ``v, pid, cd``. Python 3.7+
  dicts preserve insertion order, so the build function MUST NOT rely on
  dict-key sorting.
* JSON serialization uses ``json.dumps(payload)`` with **DEFAULT
  separators** (space after ``:`` and ``,``). NOT compact mode. Spec
  #470 + ADR-030 pin this — the frozen-byte fixture in the test suite
  guards the drift.
* ``pid`` is the canonical lowercase hyphenated UUID (``str(UUID(x))``).
* ``cd`` is the ``page_instance.challenge_day`` int; callers are
  responsible for passing a value in the expected 1..365 range.

Only :func:`encode_qr_png` touches the ``qrcode`` library, and it does
so via a LAZY import inside the function body. This matches
``html_to_pdf_bytes``'s WeasyPrint deferral pattern (render.py) and is
the single monkeypatch seam for router-level tests (spec #479, ADR-031).

Public surface is :func:`build_qr_payload`, :func:`encode_qr_png`,
:func:`qr_data_uri`. :func:`check_payload_size` is module-private and
NOT re-exported at the package level (spec #472 declares only three
public symbols).
"""

from __future__ import annotations

import base64
import io
import json
from uuid import UUID


def build_qr_payload(*, page_id: UUID | str, challenge_day: int) -> dict:
    """Build the v1 QR payload dict (ADR-030 LOCKED schema).

    The returned dict is insertion-ordered ``v, pid, cd`` — serialization
    via ``json.dumps`` with default separators will emit the keys in
    that same order, which is what the frozen-byte fixture in
    ``test_qr.py`` asserts.

    Args:
        page_id: The ``page_instance`` UUID as either a ``UUID`` object
            or a 36-char hyphenated string. Normalized via
            ``str(UUID(page_id))`` — ``ValueError`` is raised by ``UUID``
            on malformed strings.
        challenge_day: ``page_instance.challenge_day`` as an int.

    Returns:
        Dict of shape ``{"v": 1, "pid": "<uuid>", "cd": <int>}`` with
        keys in insertion order.
    """

    # Normalize via UUID() so callers passing raw strings get validation
    # for free and the emitted ``pid`` is always canonical lowercase
    # hyphenated (UUID.__str__ normalizes case).
    normalized_pid = str(UUID(str(page_id)))

    # Build keys in the LOCKED order v, pid, cd. Do NOT sort or re-order.
    return {"v": 1, "pid": normalized_pid, "cd": int(challenge_day)}


def check_payload_size(payload_json: str, *, max_bytes: int = 200) -> None:
    """Raise ``ValueError`` if the serialized payload exceeds the ceiling.

    The size check runs on the UTF-8 encoded bytes of the JSON string,
    not on the Python str length (which counts code points). The 200-byte
    default comes from spec #475 — well above the ~65-byte v1 payload so
    any overrun signals a schema regression, not a tight-budget miss.

    Module-private on purpose: callers use :func:`encode_qr_png`, which
    invokes this helper internally. Exposed at the module (not package)
    level so tests can exercise it directly.

    Args:
        payload_json: The serialized payload (``json.dumps(payload)``).
        max_bytes: Ceiling in UTF-8 bytes. Default 200.

    Raises:
        ValueError: If the byte length exceeds ``max_bytes``.
    """

    size = len(payload_json.encode("utf-8"))
    if size > max_bytes:
        raise ValueError(
            f"payload {size} bytes exceeds {max_bytes}-byte ceiling"
        )


def encode_qr_png(payload: dict) -> bytes:
    """Serialize ``payload`` to JSON and return a PNG-encoded QR image.

    The ``qrcode`` library is imported LAZILY inside the function body
    (ADR-031). This matches the ``html_to_pdf_bytes`` WeasyPrint pattern:
    pure modules (``build_qr_payload``, ``check_payload_size``,
    ``qr_data_uri``) stay importable without dragging in the heavy lib,
    and router-level tests can monkeypatch this function at its usage
    site without triggering ``qrcode``'s own imports.

    QR parameters (ADR-031):

    * ``version=None`` — let the lib pick the smallest version that fits.
    * ``error_correction=ERROR_CORRECT_M`` — ~15% damage tolerance,
      balances density vs. scanner robustness.
    * ``box_size=10`` — ~1-3KB PNG at the print physical size (30mm).
    * ``border=2`` — minimum quiet zone for reliable scanning.

    Args:
        payload: Dict from :func:`build_qr_payload`. Serialized via
            ``json.dumps(payload)`` with default separators (ADR-030).

    Returns:
        The PNG-encoded QR image as ``bytes``. Starts with the 4-byte
        PNG signature ``b"\\x89PNG"``.

    Raises:
        ValueError: Propagated from :func:`check_payload_size` when the
            serialized JSON exceeds the 200-byte ceiling.
    """

    # Serialize with DEFAULT separators per ADR-030 — do NOT pass
    # ``separators=(",",":")`` here, it would break the byte-stability
    # contract asserted by the frozen-byte fixture.
    data = json.dumps(payload)
    check_payload_size(data)

    # Lazy import — keeps qrcode out of the top-level import path and
    # preserves the monkeypatch seam for router tests (ADR-031).
    import qrcode  # noqa: PLC0415 (intentional lazy import)
    from qrcode.constants import ERROR_CORRECT_M  # noqa: PLC0415

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def qr_data_uri(png: bytes) -> str:
    """Wrap PNG bytes as a ``data:image/png;base64,...`` URI.

    Pure. No whitespace, no newlines — base64 alphabet only
    (``A-Za-z0-9+/=``). Safe to embed in an HTML ``src`` attribute.

    Args:
        png: PNG bytes, typically from :func:`encode_qr_png`.

    Returns:
        A ``data:image/png;base64,<b64>`` URI as ``str``.
    """

    return f"data:image/png;base64,{base64.b64encode(png).decode('ascii')}"


__all__ = ["build_qr_payload", "check_payload_size", "encode_qr_png", "qr_data_uri"]
