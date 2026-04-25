"""QR decode helper for the Daymark scan pipeline (M7).

This module wraps :mod:`pyzbar` to decode the QR code that the M6
:func:`daymark_pdf_engine.encode_qr_png` helper stamps onto every printed
page. The contract on the data side is byte-locked to the v1 schema
defined in ADR-030 — JSON dict ``{"v": 1, "pid": "<uuid>", "cd": <int>}``
serialized with default ``json.dumps`` separators.

If that schema ever changes, :func:`decode_qr` here MUST stay in lockstep
with :mod:`daymark_pdf_engine.qr` — bump ``v``, ship a migration. We
SOFT-fail on unknown ``v`` rather than silently accepting it: a future
``v=2`` page run through this scanner raises
:class:`UnsupportedSchemaError`, NOT a confusing key-error downstream.

The :mod:`pyzbar` import is LAZY (inside the function body), mirroring
``daymark_pdf_engine.qr.encode_qr_png``. This keeps the heavy native lib
out of the import path AND gives router/service tests a clean
monkeypatch seam at ``daymark_scan_engine.qr.pyzbar`` (or via
``importlib.reload`` patterns) without forcing every test process to
``apt install libzbar0``.

Public surface: :func:`decode_qr`. Exception hierarchy
:class:`ScanEngineError` → :class:`QRNotFoundError` /
:class:`UnsupportedSchemaError` is also defined here and re-exported by
the package ``__init__``.
"""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any
from uuid import UUID


# ---------------------------------------------------------------------------
# Lazy import seam — module-level slots so ``unittest.mock.patch`` can
# target them. Real imports happen on first :func:`decode_qr` call.
# ---------------------------------------------------------------------------


pyzbar = None  # type: ignore[assignment]
Image = None  # type: ignore[assignment]


def _ensure_pyzbar() -> tuple:
    """Return (pyzbar_module, PIL.Image_module). Imports on first call."""

    g = globals()
    pyzbar_mod = g.get("pyzbar")
    image_mod = g.get("Image")
    if pyzbar_mod is None:
        from pyzbar import pyzbar as _pyzbar  # noqa: PLC0415

        pyzbar_mod = _pyzbar
        g["pyzbar"] = _pyzbar
    if image_mod is None:
        from PIL import Image as _Image  # noqa: PLC0415

        image_mod = _Image
        g["Image"] = _Image
    return pyzbar_mod, image_mod


# ---------------------------------------------------------------------------
# Exception hierarchy — defined here, re-exported by package __init__.
# Every scan_engine error is a subclass of ``ScanEngineError`` so callers
# (the orchestrator, the API BackgroundTask) can do a single broad
# ``except ScanEngineError`` while keeping per-helper error names crisp
# at the boundary.
# ---------------------------------------------------------------------------


class ScanEngineError(Exception):
    """Base class for all scan_engine-raised errors.

    Concrete subclasses live next to the helper that raises them (this
    module for QR; ``align`` for alignment; ``checkbox`` for ROI
    classification). Catching ``ScanEngineError`` covers the whole
    pipeline; catching the subclass is for callers that need to react
    differently per failure mode (e.g. the orchestrator translates each
    one to a distinct ``errors[]`` string).
    """


class QRNotFoundError(ScanEngineError):
    """Raised when :mod:`pyzbar` returns no decoded codes for the image.

    Distinct from :class:`UnsupportedSchemaError` — the QR is missing
    entirely (bad photo, scanner couldn't lock onto a fiducial), not
    just unreadable. The orchestrator translates this to
    ``errors=["qr_not_detected"]``.
    """


class UnsupportedSchemaError(ScanEngineError):
    """Raised when a decoded QR's payload doesn't match the v1 schema.

    Covers four sub-cases, all funnelled into one error type because the
    user-visible response is identical (``errors=["unsupported_schema"]``):

    * Payload is not valid UTF-8 JSON.
    * Top-level value is not a dict.
    * ``v`` is missing or not equal to ``1``.
    * ``pid`` / ``cd`` missing, wrong type, or fail their value checks.

    The error message preserves the offending value for debugging.
    """


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def decode_qr(image_bytes: bytes) -> dict[str, Any]:
    """Decode the M6 QR payload from a page photo.

    Loads the image via Pillow (any format Pillow can read — JPEG, PNG,
    HEIC via plugin, etc.), hands it to :mod:`pyzbar`, and parses the
    first decoded code as a v1 JSON payload.

    The ``pyzbar`` (and Pillow) import is LAZY. This is the mock seam:
    tests can patch ``daymark_scan_engine.qr.pyzbar`` after the first
    call, or pass an ``unittest.mock.patch`` on this module's
    ``decode_qr`` itself to avoid the native lib entirely.

    Args:
        image_bytes: Raw bytes of the photo containing the QR. Pillow
            normalizes the input — no re-encode required upstream.

    Returns:
        A dict with the decoded payload AND the QR polygon for
        downstream alignment::

            {
                "v": 1,
                "pid": "<canonical lowercase hyphenated UUID str>",
                "cd": <positive int>,
                "polygon": [(x1, y1), (x2, y2), (x3, y3), (x4, y4)],
                "raw": "<original UTF-8 string from the QR>",
            }

        ``polygon`` is the 4 corner pixel coordinates in pyzbar's order
        (TL, TR, BR, BL — standard for the lib). ``raw`` is the
        unmodified decoded string for debugging / logging.

    Raises:
        QRNotFoundError: pyzbar returned an empty list. No QR detected.
        UnsupportedSchemaError: A QR was found but its payload doesn't
            match the v1 schema. See class docstring for sub-cases.
    """

    # Lazy imports — the mock seam. ``_ensure_pyzbar`` reads
    # module-level globals so ``patch("daymark_scan_engine.qr.pyzbar", ...)``
    # in tests overrides the real lib.
    pyzbar_mod, image_mod = _ensure_pyzbar()

    image = image_mod.open(BytesIO(image_bytes))
    decoded = pyzbar_mod.decode(image)

    if not decoded:
        raise QRNotFoundError("no QR code detected")

    obj = decoded[0]

    # ``obj.data`` is bytes from pyzbar. Decode as UTF-8 first; any
    # other encoding here is a schema violation.
    try:
        raw = obj.data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedSchemaError(
            f"QR payload not valid UTF-8: {exc}"
        ) from exc

    # Parse the JSON envelope. Any json error → schema error.
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UnsupportedSchemaError(
            f"QR payload not valid JSON: {raw!r}"
        ) from exc

    # Top-level must be a dict.
    if not isinstance(payload, dict):
        raise UnsupportedSchemaError(
            f"QR payload must be a JSON object, got {type(payload).__name__}"
        )

    # Validate ``v``.
    version = payload.get("v")
    if version != 1:
        raise UnsupportedSchemaError(
            f"unsupported QR schema version: {version!r}"
        )

    # Validate ``pid``.
    pid = payload.get("pid")
    if not isinstance(pid, str):
        raise UnsupportedSchemaError(
            f"QR payload pid must be a string, got {type(pid).__name__}"
        )
    try:
        # Round-trip via UUID() to validate AND normalize to canonical form.
        normalized_pid = str(UUID(pid))
    except (ValueError, AttributeError) as exc:
        raise UnsupportedSchemaError(
            f"QR payload pid is not a valid UUID: {pid!r}"
        ) from exc

    # Validate ``cd``.
    cd = payload.get("cd")
    # ``isinstance(cd, bool)`` short-circuit: bool is a subclass of int
    # in Python; we explicitly reject booleans here so a typo'd
    # ``"cd": true`` doesn't pass as ``cd == 1``.
    if isinstance(cd, bool) or not isinstance(cd, int):
        raise UnsupportedSchemaError(
            f"QR payload cd must be an int, got {type(cd).__name__}"
        )
    if cd <= 0:
        raise UnsupportedSchemaError(
            f"QR payload cd must be a positive int, got {cd!r}"
        )

    # Polygon: pyzbar returns a list of ``Point(x=..., y=...)``
    # namedtuples. Normalize to plain ``(int, int)`` tuples to keep the
    # public surface free of pyzbar-specific types.
    polygon = [(int(p.x), int(p.y)) for p in obj.polygon]

    return {
        "v": 1,
        "pid": normalized_pid,
        "cd": int(cd),
        "polygon": polygon,
        "raw": raw,
    }


__all__ = [
    "ScanEngineError",
    "QRNotFoundError",
    "UnsupportedSchemaError",
    "decode_qr",
]
