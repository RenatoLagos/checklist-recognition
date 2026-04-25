"""Pipeline orchestration for the Daymark scan engine (M7).

:func:`process_scan` is the single entry point the API BackgroundTask
layer calls. It chains :func:`decode_qr` → :func:`align_image` →
:func:`classify_checkbox` for every ROI in the supplied map, surfacing
all errors as strings in :class:`ScanResult.errors` rather than raising.

This boundary is deliberate (design #619, #618 — orchestrator-semantics
note): ``process_scan`` SWALLOWS internal exceptions and presents a
single :class:`ScanResult` to the caller. The API layer translates
that to HTTP status / DB rows; ``scan_engine`` itself stays pure (no
DB, no filesystem, no clock, no logging).

Failure semantics:

* QR not detected / unsupported schema → return early with
  ``decoded_pid=None``, ``decoded_cd=None``, ``aligned_image_bytes=None``,
  ``raw_cv={}``, and ``errors=["qr_not_detected"]`` (or
  ``"unsupported_schema"``).
* QR decoded but ``expected_pid`` was supplied and doesn't match → return
  early with the decoded pid + cd populated but no aligned image and
  ``errors=["pid_mismatch"]``.
* Alignment failure → return with decoded pid + cd, no aligned image,
  ``errors=["alignment_failed"]``.
* Per-item ROI bounds error → record ``errors.append("roi_bounds:<id>")``
  but continue processing other items.
* All other items succeed → ``raw_cv[<item_id>] = {value, confidence}``
  and the empty-error ``ScanResult`` is returned.

The function is PURE — same inputs always produce the same output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .align import AlignmentError, align_image
from .checkbox import RoiBoundsError, classify_checkbox
from .qr import QRNotFoundError, UnsupportedSchemaError, decode_qr


# ---------------------------------------------------------------------------
# Result DTO
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScanResult:
    """Output of :func:`process_scan`.

    Frozen so the API layer can pass it around without worrying about
    accidental mutation. Plain-data — no methods beyond what
    ``@dataclass`` generates.

    Attributes:
        decoded_pid: ``page_instance.id`` UUID string from the QR, or
            ``None`` when QR decoding failed entirely. ALWAYS set when
            ``alignment_failed`` is the error (we got a valid QR before
            alignment crashed).
        decoded_cd: ``challenge_day`` int from the QR, paired with
            ``decoded_pid``. Same nullability rules.
        aligned_image_bytes: JPEG-encoded canonical-page image from
            :func:`align_image`. ``None`` on QR or alignment failure
            (per-item ROI errors do NOT clear this — the alignment
            succeeded, only individual classifications failed).
        raw_cv: Per-item classification results keyed by stringified
            ``template_item_id``. Each value is
            ``{"value": <"filled"|"empty"|"ambiguous">,
              "confidence": <float in [0, 1]>}``. Empty dict when no
            classifications were performed (QR / pid / alignment
            failure, or the caller passed ``roi_map=None``).
        errors: Ordered list of error tokens from this run. Empty list
            means full success. Per-item errors are formatted as
            ``"roi_bounds:<template_item_id>"``.
    """

    decoded_pid: str | None
    decoded_cd: int | None
    aligned_image_bytes: bytes | None
    raw_cv: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def process_scan(
    image_bytes: bytes,
    *,
    expected_pid: str | None = None,
    roi_map: dict[str, dict[str, float]] | None = None,
    paper_size: str = "A4",
) -> ScanResult:
    """Run the full scan pipeline on a single page photo.

    Args:
        image_bytes: Raw bytes of the photo.
        expected_pid: Optional UUID string of the
            ``page_instance`` the user claims to be uploading. When
            provided, a mismatch with the decoded QR's ``pid`` short-
            circuits processing with ``errors=["pid_mismatch"]``.
        roi_map: Optional dict of ``{template_item_id_str: {x, y, w, h}}``
            for boolean items on the page. Typically the caller fetches
            this from ``template_items.roi_config`` on the joined
            template via ``page_instance.template_id``. ``None`` skips
            classification (alignment still runs).
        paper_size: ``"A4"`` (default) or ``"Letter"``. Forwarded to
            :func:`align_image`.

    Returns:
        :class:`ScanResult` capturing decoded metadata, the aligned
        image (if alignment succeeded), per-item classifications, and
        any error tokens. NEVER raises a :class:`ScanEngineError` — all
        scan_engine exceptions are translated to ``errors[]``.
    """

    # ---- Step 1: decode the QR.
    try:
        qr_payload = decode_qr(image_bytes)
    except QRNotFoundError:
        return ScanResult(
            decoded_pid=None,
            decoded_cd=None,
            aligned_image_bytes=None,
            raw_cv={},
            errors=["qr_not_detected"],
        )
    except UnsupportedSchemaError:
        return ScanResult(
            decoded_pid=None,
            decoded_cd=None,
            aligned_image_bytes=None,
            raw_cv={},
            errors=["unsupported_schema"],
        )

    decoded_pid: str = qr_payload["pid"]
    decoded_cd: int = qr_payload["cd"]
    polygon: list[tuple[int, int]] = qr_payload["polygon"]

    # ---- Step 2: PID match check (only when caller supplied expectation).
    if expected_pid is not None and decoded_pid != expected_pid:
        return ScanResult(
            decoded_pid=decoded_pid,
            decoded_cd=decoded_cd,
            aligned_image_bytes=None,
            raw_cv={},
            errors=["pid_mismatch"],
        )

    # ---- Step 3: align the image.
    try:
        aligned_bytes = align_image(
            image_bytes,
            polygon,
            paper_size=paper_size,
        )
    except AlignmentError:
        return ScanResult(
            decoded_pid=decoded_pid,
            decoded_cd=decoded_cd,
            aligned_image_bytes=None,
            raw_cv={},
            errors=["alignment_failed"],
        )

    # ---- Step 4: classify each ROI.
    raw_cv: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    if roi_map:
        # Iterate in dict-insertion order — same order the caller
        # supplied. Tests rely on this so they can predict the
        # raw_cv key set.
        for item_id, roi in roi_map.items():
            try:
                value, confidence = classify_checkbox(aligned_bytes, roi)
            except RoiBoundsError as exc:
                # Per-item failure — record but continue.
                errors.append(f"roi_bounds:{item_id}")
                # Preserve the underlying message for log-side debugging
                # (callers can split on ":" to recover the item id).
                errors[-1] += f":{exc}"
                continue
            raw_cv[item_id] = {"value": value, "confidence": confidence}

    # ---- Step 5: assemble the success result.
    return ScanResult(
        decoded_pid=decoded_pid,
        decoded_cd=decoded_cd,
        aligned_image_bytes=aligned_bytes,
        raw_cv=raw_cv,
        errors=errors,
    )


__all__ = ["ScanResult", "process_scan"]
