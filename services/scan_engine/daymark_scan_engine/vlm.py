"""VLM-backed checkbox classifier for the Daymark scan engine (M7-Path-C).

This module replaces the classical OpenCV threshold pipeline
(:mod:`daymark_scan_engine.checkbox`) with a vision call to Anthropic
Claude Haiku 4.5. Real photos taken in the field — uneven lighting, ink
that bleeds, X marks vs check marks vs scribbles — turned out to be
impossible to classify reliably with Otsu thresholding on a
deskewed-from-QR ROI crop. The VLM looks at the whole page and decides
per-item whether the checkbox next to a labeled row is marked, with
calibrated confidence and no homography needed.

Boundary
========

Per ADR-038, ``cv2``/``pyzbar``/``PIL`` (and now ``anthropic``) stay
confined to ``services/scan_engine`` — the API layer only ever imports
from :mod:`daymark_scan_engine`. The output shape is the same kind of
dict the classical classifier produced (``{template_item_id: {value,
confidence}}``) plus a new ``source: 'vlm'`` field so the downstream
review screen can tell the two pipelines apart if we ever ship them
side by side.

Model + caching strategy
========================

* Model: ``claude-haiku-4-5-20251001`` — vision-capable, fast, cheap.
  We pin the dated alias for reproducibility per the migration guide;
  the bare alias ``claude-haiku-4-5`` would silently jump to a future
  retrain.
* The system prompt + tool schema are static across every call, so we
  put a single ``cache_control: ephemeral`` breakpoint on the system
  prompt block. Tools render before system in the cache prefix, so that
  one breakpoint covers both. The image content block is per-scan and
  never cached (changes every request — caching it would never read).
  Items list is per-scan too and lands after the breakpoint so the
  cache is never invalidated by template changes.
* Tool use with forced ``tool_choice`` skips the JSON-parsing fragility
  of free-form text — the SDK gives us the parsed object straight from
  the tool input.

Output mapping
==============

VLM tool result: ``items: [{index, marked, confidence}]`` indexed
0-based against the order the caller supplied. We map back to the
caller-supplied ``ItemForClassification.id`` and emit:

    {
        item_id: {
            "value": "filled" | "empty",
            "confidence": <0.0 .. 1.0>,
            "source": "vlm",
        }
    }

The classical classifier's ``"ambiguous"`` value is NOT emitted by the
VLM path — Haiku always returns a binary decision. The frontend
``ScanReview`` defaults unknown values to ``False`` so dropping
``"ambiguous"`` is safe.

Failure semantics
=================

If the SDK call raises (network, rate limit, API error, missing key),
the function lets the exception propagate. The orchestrator
(``scan_processor.py``) catches everything and translates it to
``processing_status='failed'`` with ``error='vlm_unavailable'``.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import for type-checking only
    from anthropic import Anthropic


# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------


# The dated alias for the Haiku 4.5 release we tested against. NEVER
# downgrade to the bare alias (``claude-haiku-4-5``) — that's a moving
# target and our cache prefix + tool schema are pinned to this revision.
DEFAULT_MODEL: str = "claude-haiku-4-5-20251001"


# Static system prompt. Cached via ``cache_control`` on the block — see
# ``classify_via_vlm`` body. Kept as a module constant so any byte-level
# edit invalidates the cache deliberately, not by accident.
SYSTEM_PROMPT: str = (
    "You are a checkbox-state classifier for printed habit-tracker pages. "
    "Given a photograph of one printed page and an ordered, numbered list "
    "of items that appear on that page, decide for each item whether its "
    "checkbox is MARKED or EMPTY.\n"
    "\n"
    "Rules:\n"
    "- Any visible mark on the checkbox counts as MARKED — an X, a "
    "checkmark, a fill, a scribble, a dot of pen pressure, a circle, a "
    "diagonal line. The mark does not need to be neat or fully inside the "
    "box.\n"
    "- EMPTY means the box has no mark at all (or only printer noise / a "
    "fleck of dust / a faint shadow that is clearly not a deliberate "
    "user mark).\n"
    "- Match items by their printed label. Items in the list appear on "
    "the page in roughly the same vertical order, but trust the label "
    "text over position when in doubt.\n"
    "- Confidence reflects how sure you are about THIS item: 1.0 = "
    "obvious, 0.5 = genuinely on the fence (half-erased, mark partially "
    "covers the box edge), <0.5 = bad photo / occluded / cannot tell.\n"
    "- Never refuse. If an item is impossible to see, return marked=false "
    "with confidence < 0.3 — the human review UI will flag low-confidence "
    "items for manual override.\n"
    "\n"
    "You MUST respond by calling the report_checkboxes tool exactly once. "
    "Do not produce free-form text."
)


# Tool schema. Forced via ``tool_choice`` so the model can't sidestep
# into prose. Order of properties matters for byte-exact cache stability
# — sort_keys is implicit in the dict literal here, so leave the keys in
# this order.
REPORT_CHECKBOXES_TOOL: dict[str, Any] = {
    "name": "report_checkboxes",
    "description": (
        "Report the marked/empty state for every checkbox the user just "
        "described, indexed against the supplied item list."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "description": (
                    "One entry per item, in the same order as the user "
                    "supplied them. Index is 0-based."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "minimum": 0,
                            "description": (
                                "0-based position in the input items list."
                            ),
                        },
                        "marked": {
                            "type": "boolean",
                            "description": (
                                "True if the checkbox has any user mark, "
                                "false if it's empty."
                            ),
                        },
                        "confidence": {
                            "type": "number",
                            "minimum": 0,
                            "maximum": 1,
                            "description": (
                                "Calibrated confidence in this decision, "
                                "0.0 to 1.0."
                            ),
                        },
                    },
                    "required": ["index", "marked", "confidence"],
                },
            },
        },
        "required": ["items"],
    },
}


# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemForClassification:
    """A single template item the VLM should classify on this scan.

    Attributes:
        id: Stringified ``template_item_id`` (UUID). Round-tripped back
            into :class:`ClassifierResult.raw_cv` keys; never sent to
            the VLM (the VLM works against ordered indices, not UUIDs,
            so the page text never grows by 36 chars per item).
        label: Human-readable label printed next to the checkbox on the
            page (e.g. ``"Agua 2L"``). The VLM uses this to match the
            list entry to the visual row on the page when ordering is
            ambiguous.
    """

    id: str
    label: str


@dataclass(frozen=True)
class ClassifierResult:
    """Output of :func:`classify_via_vlm`.

    Mirrors the classical classifier's relevant fields (``raw_cv`` +
    optional ``errors``) so the orchestrator can swap one path for the
    other without rewiring its persistence step.

    Attributes:
        raw_cv: ``{item_id: {"value": "filled"|"empty", "confidence":
            float, "source": "vlm"}}``. Empty dict when no items were
            supplied.
        errors: Ordered list of error tokens. Empty on success. The VLM
            path doesn't currently emit errors via this field — the SDK
            raises and the caller catches — but the field exists to
            keep the result shape symmetric with
            :class:`ScanResult` for any future expansion.
    """

    raw_cv: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _build_anthropic_client() -> Anthropic:
    """Return an :class:`anthropic.Anthropic` from ``ANTHROPIC_API_KEY``.

    Imported lazily so the scan engine package keeps booting on hosts
    without the ``anthropic`` extra installed (e.g. legacy CI lanes
    that exercise the QR / align modules in isolation). Raises a clear
    ``RuntimeError`` if the env var is unset — local dev that doesn't
    plan to scan anything can leave the key missing without crashing
    at import.
    """

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set; cannot reach the Claude vision "
            "API. Set the environment variable or pass an explicit "
            "client= to classify_via_vlm()."
        )
    # Local import — see _build_anthropic_client docstring.
    from anthropic import Anthropic  # noqa: PLC0415

    return Anthropic(api_key=api_key)


def _detect_image_media_type(image_bytes: bytes) -> str:
    """Return ``image/jpeg`` or ``image/png`` from the leading magic bytes.

    The upload pipeline (``apps/api/daymark_api/routers/scans.py``)
    re-encodes everything as JPEG before persisting to disk, so in
    production this nearly always returns ``image/jpeg``. We sniff
    anyway as a safety net so the VLM call doesn't 400 on a media-type
    mismatch if the upstream changes its mind.
    """

    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    # JPEG SOI is 0xFF 0xD8 0xFF — the third byte varies by encoder.
    if image_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    # Default to JPEG — same as the upload normalization. Anthropic's
    # vision API will reject a true mismatch with a clear 400.
    return "image/jpeg"


def _format_items_text(items: list[ItemForClassification]) -> str:
    """Render the ordered item list as numbered plain text for the user turn."""

    lines = ["Items on this page (1-indexed for human reading):"]
    for i, item in enumerate(items):
        # Index in tool output is 0-based; we render 1-based here purely
        # for the model's benefit (LLMs handle 1-indexed lists more
        # robustly than 0-indexed). The tool schema's ``index`` is what
        # we round-trip — the prose list is just for grounding.
        lines.append(f"{i + 1}. {item.label}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_via_vlm(
    image_bytes: bytes,
    items: list[ItemForClassification],
    *,
    client: Anthropic | None = None,
    model: str = DEFAULT_MODEL,
) -> ClassifierResult:
    """Classify the checkboxes on ``image_bytes`` against ``items``.

    Sends the image plus the ordered item list to Anthropic Claude
    Haiku 4.5 with a forced tool call. The model decides ``marked`` /
    ``empty`` for each item with calibrated ``confidence``.

    Args:
        image_bytes: Raw bytes of the page photo (JPEG or PNG; the
            upload pipeline normalizes to JPEG, so usually that). Will
            be base64-encoded into the request.
        items: Ordered list of items the model should classify. Order
            is significant — the tool's ``index`` field rounds-trips
            against this list. Empty list short-circuits to an empty
            ``raw_cv`` (no API call made).
        client: Optional injected SDK client for tests. Defaults to
            building one from ``ANTHROPIC_API_KEY`` via
            :func:`_build_anthropic_client`.
        model: Model ID to use. Defaults to :data:`DEFAULT_MODEL`. Tests
            occasionally override to a stub string when the fake client
            doesn't care about the model field.

    Returns:
        :class:`ClassifierResult` whose ``raw_cv`` is keyed by
        ``items[i].id`` for every item the model returned.

    Raises:
        RuntimeError: ``ANTHROPIC_API_KEY`` missing and no ``client=``
            passed.
        anthropic.APIError: Any SDK-level failure (network, auth, rate
            limit, server error). The caller (``scan_processor``)
            catches this and marks the scan as ``vlm_unavailable``.
    """

    # Empty input — no point burning a network round trip.
    if not items:
        return ClassifierResult(raw_cv={}, errors=[])

    sdk_client = client or _build_anthropic_client()

    # Encode the image once. Anthropic accepts up to ~5MB / 8000x8000;
    # the upload pipeline already caps the longest edge at ~2000px, so
    # we land well under both limits.
    image_b64 = base64.standard_b64encode(image_bytes).decode("ascii")
    media_type = _detect_image_media_type(image_bytes)

    items_text = _format_items_text(items)

    # System prompt + tool schema are the cache-stable prefix. The
    # ``cache_control`` block goes on the system prompt; tools render
    # before system in the prefix so a single breakpoint covers both
    # (see prompt-caching guide § Placement patterns / "Large system
    # prompt shared across many requests").
    system_blocks = [
        {
            "type": "text",
            "text": SYSTEM_PROMPT,
            "cache_control": {"type": "ephemeral"},
        }
    ]

    user_content = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": image_b64,
            },
        },
        {
            "type": "text",
            "text": items_text,
        },
    ]

    response = sdk_client.messages.create(
        model=model,
        max_tokens=2048,
        system=system_blocks,
        tools=[REPORT_CHECKBOXES_TOOL],
        tool_choice={"type": "tool", "name": "report_checkboxes"},
        messages=[
            {"role": "user", "content": user_content},
        ],
    )

    # Find the tool_use block. With forced tool_choice we expect
    # exactly one — if the model produces text alongside, ignore it
    # (the system prompt already tells it not to).
    tool_input: dict[str, Any] | None = None
    for block in response.content:
        block_type = getattr(block, "type", None)
        if block_type == "tool_use" and getattr(block, "name", None) == "report_checkboxes":
            tool_input = getattr(block, "input", None)
            break

    if not isinstance(tool_input, dict):
        # Defensive: forced tool_choice should make this unreachable.
        # If we get here the API shape changed under us.
        return ClassifierResult(
            raw_cv={},
            errors=["vlm_no_tool_call"],
        )

    reported: list[Any] = tool_input.get("items") or []
    raw_cv: dict[str, dict[str, Any]] = {}
    for entry in reported:
        if not isinstance(entry, dict):
            continue
        try:
            idx = int(entry["index"])
        except (KeyError, TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(items):
            # Out-of-range index — model hallucinated. Skip; we'd
            # rather miss a row than corrupt another item's bucket.
            continue
        marked = bool(entry.get("marked"))
        try:
            confidence = float(entry.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        # Clamp into [0, 1] as a paranoia step — schema enforces it
        # but model arithmetic can drift.
        confidence = max(0.0, min(1.0, confidence))

        raw_cv[items[idx].id] = {
            "value": "filled" if marked else "empty",
            "confidence": confidence,
            "source": "vlm",
        }

    return ClassifierResult(raw_cv=raw_cv, errors=[])


__all__ = [
    "DEFAULT_MODEL",
    "SYSTEM_PROMPT",
    "REPORT_CHECKBOXES_TOOL",
    "ItemForClassification",
    "ClassifierResult",
    "classify_via_vlm",
]
