"""Daymark PDF engine — printable page renderer (M5).

Public API is intentionally narrow: the API router only needs the
orchestrator (:func:`render_page_to_path`) and the DTO
(:class:`RenderItem`). The rest is exported so unit tests can exercise
each layer in isolation without reaching into submodules.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** the
``ItemType`` literal alias and the per-row ``type`` discriminator on
:class:`RenderItem` / :class:`RoiInputItem` are gone. Every rendered
item is implicitly a checkbox.
"""

from __future__ import annotations

from .context import RenderItem, build_context
from .i18n import DEFAULT_LANG, STRINGS, get_strings
from .io import render_page_to_path
from .qr import build_qr_payload, encode_qr_png, qr_data_uri
from .render import html_to_pdf_bytes, render_html
from .roi import RoiInputItem, compute_roi_map

__version__ = "0.0.0"

__all__ = [
    # Orchestrator — the router's entry point.
    "render_page_to_path",
    # DTOs + context plumbing.
    "RenderItem",
    "build_context",
    # Render primitives — exposed for tests + potential CLI reuse.
    "render_html",
    "html_to_pdf_bytes",
    # QR helpers (M6). ``check_payload_size`` is intentionally NOT
    # re-exported at the package level (spec #472 — three public symbols).
    "build_qr_payload",
    "encode_qr_png",
    "qr_data_uri",
    # ROI emission (M7 / ADR-041). Pure function over template items —
    # used by the API render endpoint to populate
    # ``template_items.roi_config`` so the scan_engine has deterministic
    # checkbox geometry.
    "RoiInputItem",
    "compute_roi_map",
    # i18n.
    "DEFAULT_LANG",
    "STRINGS",
    "get_strings",
]
