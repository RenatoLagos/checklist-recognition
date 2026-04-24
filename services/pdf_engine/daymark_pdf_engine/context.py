"""Pure context builder for the Jinja PDF template.

``build_context`` takes the structured inputs the API router already has
(template fields, the day number, a pre-filtered+sorted item list, etc.)
and returns a plain ``dict`` that the Jinja template consumes. Keeping
this step pure means HTML unit tests can exercise it without the
database, the FastAPI layer, or WeasyPrint.

The ``RenderItem`` DTO is deliberately NOT the ORM ``TemplateItem`` —
rendering only needs a label, a type discriminator, and a sort index.
The router converts ORM rows into frozen ``RenderItem`` instances (per
M5 design `render-api-b`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from .i18n import DEFAULT_LANG, STRINGS, get_strings

# Discriminator values mirror the ``ck_template_items_type`` CHECK in
# ``apps/api/daymark_api/models/template_item.py``. Keeping the literal
# in lockstep with the DB constraint means a typo here is a type error
# at the router boundary, not a silent mis-render at runtime.
ItemType = Literal["checkbox", "text", "number"]


@dataclass(frozen=True)
class RenderItem:
    """One row in the items block of the printable page.

    Attributes:
        type: The item kind — drives which blank placeholder the template
            renders (checkbox square, underline, number box). Must be one
            of the three values defined by ``ItemType``.
        label: The text printed next to the placeholder. Untrusted —
            autoescaped by Jinja at render time.
        position_index: Stable sort key. The renderer does NOT re-sort;
            callers pass an already-ordered list.
    """

    type: ItemType
    label: str
    position_index: int


def build_context(
    *,
    template_title: str,
    template_subtitle: str | None,
    template_language: str | None,
    paper_size: str,
    items: list[RenderItem],
    challenge_day: int,
    challenge_total: int | None,
    iso_date: date,
    display_date: str,
    qr_data_uri: str | None = None,
) -> dict[str, Any]:
    """Assemble the Jinja render context from router-level inputs.

    The function is pure: no I/O, no logging, no side effects. All
    language fallback happens through :func:`get_strings`, and the
    ``day_of_total`` string is pre-formatted here (rather than in Jinja)
    so the template stays logic-free.

    Args:
        template_title: Required, human-readable title.
        template_subtitle: Optional sub-heading; rendered when truthy.
        template_language: Two-letter code from ``template.language``;
            ``None`` or unknown codes fall back to the canonical ``es``.
        paper_size: ``"A4"`` or ``"Letter"`` — injected into the CSS
            ``@page`` rule at template-render time.
        items: Pre-filtered (``is_active=True``) and sorted (by
            ``position_index``) list of :class:`RenderItem`.
        challenge_day: 1-based index of the rendered page within its
            challenge.
        challenge_total: Total number of days in the challenge, or
            ``None`` for ad-hoc pages that have no parent challenge.
        iso_date: Page date in ISO form (``YYYY-MM-DD``). Rendered as a
            secondary date label.
        display_date: Human-formatted date (locale-aware string the
            router produces).
        qr_data_uri: Optional ``data:image/png;base64,...`` URI for the
            rendered QR code (M6). ``None`` when the caller is rendering
            without QR orchestration (unit tests, CLI preview); the
            template falls back to the dotted placeholder in that case.

    Returns:
        A dict with keys: ``t`` (i18n strings), ``lang``, ``title``,
        ``subtitle``, ``items``, ``paper_size``, ``day_of_total``,
        ``iso_date``, ``display_date``, ``qr_data_uri``. Consumed
        verbatim by ``render_html``.
    """

    strings = get_strings(template_language)

    # ``lang`` exposed to the template must agree with the strings we
    # chose, so unknown inputs appear as ``"es"`` in ``<html lang=...>``.
    resolved_lang = (
        template_language
        if template_language in STRINGS
        else DEFAULT_LANG
    )

    # Pre-format ``day_of_total`` with Python's ``str.format`` (Jinja
    # stays dumb). When the page has no challenge, ``challenge_total``
    # is ``None`` — render a literal ``"?"`` so the label still reads
    # coherently (e.g. "Día 7 de ?") without leaking ``None``.
    day_of_total = strings["day_of_total"].format(
        n=challenge_day,
        m=challenge_total if challenge_total is not None else "?",
    )

    return {
        "t": strings,
        "lang": resolved_lang,
        "title": template_title,
        "subtitle": template_subtitle,
        "items": items,
        "paper_size": paper_size,
        "day_of_total": day_of_total,
        "iso_date": iso_date.isoformat(),
        "display_date": display_date,
        # Pass-through: the template conditionally swaps between the real
        # QR image (``<img>``) and the dotted placeholder (``<div>``) on
        # the truthiness of this key. M5 unit tests omit it — the
        # default ``None`` keeps the placeholder branch.
        "qr_data_uri": qr_data_uri,
    }


__all__ = ["ItemType", "RenderItem", "build_context"]
