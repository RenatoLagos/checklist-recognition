"""Daymark scan engine public API (M7).

This package wraps OpenCV + pyzbar to decode the M6-stamped QR on a
printed page, deskew the photo into a canonical page-shaped image,
and ternary-classify each pre-known checkbox ROI.

Public surface (ADR-038):

* :func:`decode_qr` — wraps :mod:`pyzbar`. Raises
  :class:`QRNotFoundError` / :class:`UnsupportedSchemaError`.
* :func:`align_image` — wraps :mod:`cv2`. Raises :class:`AlignmentError`.
* :func:`classify_checkbox` — wraps :mod:`cv2`. Raises
  :class:`RoiBoundsError`.
* :func:`process_scan` — orchestrator. NEVER raises a
  :class:`ScanEngineError`; errors surface in
  :class:`ScanResult.errors`.
* :class:`ScanResult` — orchestrator output DTO.
* Exception hierarchy: :class:`ScanEngineError` (base) →
  :class:`QRNotFoundError`, :class:`UnsupportedSchemaError`,
  :class:`AlignmentError`, :class:`RoiBoundsError`.

Per ADR-038, ``pyzbar``/``cv2``/``PIL`` MUST stay confined to this
package — :mod:`apps.api` only ever imports
:mod:`daymark_scan_engine`.

Boolean-only scope per ADR-039: M7 ships checkbox classification only.
Text and number items continue to flow through the manual M4 path.
"""

from __future__ import annotations

from .align import AlignmentError, align_image
from .checkbox import ClassifiedValue, RoiBoundsError, classify_checkbox
from .orchestrator import ScanResult, process_scan
from .qr import (
    QRNotFoundError,
    ScanEngineError,
    UnsupportedSchemaError,
    decode_qr,
)
from .vlm import (
    DEFAULT_MODEL as VLM_DEFAULT_MODEL,
    ClassifierResult,
    ItemForClassification,
    classify_via_vlm,
)


__version__ = "0.1.0"


__all__ = [
    # Functions.
    "decode_qr",
    "align_image",
    "classify_checkbox",
    "classify_via_vlm",
    "process_scan",
    # DTOs / type aliases.
    "ScanResult",
    "ClassifiedValue",
    "ItemForClassification",
    "ClassifierResult",
    # VLM constants.
    "VLM_DEFAULT_MODEL",
    # Exception hierarchy.
    "ScanEngineError",
    "QRNotFoundError",
    "UnsupportedSchemaError",
    "AlignmentError",
    "RoiBoundsError",
    # Package metadata.
    "__version__",
]
