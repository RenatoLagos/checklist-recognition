"""Jinja HTML render + WeasyPrint PDF primitives.

The module is split into two layers on purpose:

* :func:`render_html` is pure — Jinja only. Unit tests can assert on the
  HTML string without touching WeasyPrint (which is the slow, binary-
  emitting part).
* :func:`html_to_pdf_bytes` is the ONLY function that imports WeasyPrint.
  That keeps it as the single mock seam for router-level tests (see
  `M5 design render-api-b`).

The Jinja environment uses ``PackageLoader`` rather than
``FileSystemLoader`` so template discovery works under both editable
installs (``uv sync`` in dev) and wheel installs (Docker image).
Autoescape is enabled for the ``html`` + ``xml`` families — untrusted
user strings (title, subtitle, labels) reach the template unescaped
otherwise.

The page stylesheet ALSO ships as a Jinja template (``page.css.j2``)
and is rendered with the canonical ``LAYOUT`` singleton from
``_layout.py`` at every render call. That makes ``_layout.LAYOUT`` the
single source of truth for page geometry — both ``roi.py`` (bbox
emitter) and the CSS template consume it. Rendering the CSS via Jinja
is cheap (kilobytes of text, microseconds) and removes the silent-drift
trap of duplicated dimension constants. The rendered CSS string is
injected into ``page.html.j2`` via ``{{ css|safe }}``; the ``|safe``
filter is required because Jinja's autoescape would otherwise mangle
the CSS punctuation.
"""

from __future__ import annotations

from typing import Any

from jinja2 import Environment, PackageLoader

from ._layout import LAYOUT

# Module-level Jinja environment — thread-safe and cheap to reuse across
# renders. Creating a fresh Environment per request is wasteful and also
# churns the internal template cache.
#
# ``autoescape=True`` is unconditional on purpose: the templates we ship
# are ``page.html.j2`` and ``page.css.j2`` (``.j2`` suffix). Using
# ``select_autoescape`` with the default extension list would NOT match
# ``.j2`` and would silently disable HTML escaping — letting untrusted
# ``template.title``, ``template.subtitle``, and item labels inject
# script tags into the PDF. Forcing ``True`` is simpler than adding the
# extensions to the matcher and removes the foot-gun entirely.
#
# For the CSS template, autoescape is harmless: all interpolated values
# come from ``LAYOUT`` (floats), never from user input, and CSS doesn't
# carry ``<`` / ``>`` / ``&`` characters in our stylesheet. The output
# is injected via ``|safe`` into the HTML wrapper anyway.
_JINJA_ENV = Environment(
    loader=PackageLoader("daymark_pdf_engine", "templates"),
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_html(context: dict[str, Any]) -> str:
    """Render the printable page template to an HTML string.

    Renders ``page.css.j2`` with the canonical ``LAYOUT`` singleton
    (single source of truth for page dimensions — see ``_layout.py``)
    and injects the resulting CSS string as ``context["css"]`` before
    rendering ``page.html.j2``. The caller's ``context`` is NOT
    mutated — we build a shallow copy.

    Args:
        context: Dict produced by :func:`.context.build_context`. MUST
            include the keys that template relies on (``title``,
            ``items``, ``t``, ``day_of_total``, ``lang``,
            ``paper_size``, ``iso_date``, ``display_date``).

    Returns:
        The rendered HTML document as a string. Suitable input for
        :func:`html_to_pdf_bytes`.
    """

    css_template = _JINJA_ENV.get_template("page.css.j2")
    css_text = css_template.render(layout=LAYOUT)

    html_template = _JINJA_ENV.get_template("page.html.j2")
    # Shallow copy + inject the stylesheet so callers don't see the
    # ``css`` key appearing in their dict after a render.
    merged: dict[str, Any] = {**context, "css": css_text}
    return html_template.render(**merged)


def html_to_pdf_bytes(html: str, paper_size: str) -> bytes:
    """Rasterize an HTML string to a single PDF byte stream.

    Ballotboxes and underlines are CSS-positioned at print sizes; the
    ``paper_size`` argument is informational (the actual media box is
    set by ``@page`` rules in the CSS + the inline override the template
    emits for Letter). The parameter is kept in the public signature so
    callers don't have to reach into the context dict, and so this layer
    can grow CLI overrides without touching upstream code.

    Args:
        html: Fully-rendered HTML document from :func:`render_html`.
        paper_size: ``"A4"`` or ``"Letter"``. Currently unused
            directly — retained for API symmetry with the router layer.

    Returns:
        The PDF document as ``bytes``. Callers are responsible for
        persistence; see :func:`.io.render_page_to_path` for the atomic
        write orchestrator.
    """

    # Local import — keeps WeasyPrint out of the import path of pure
    # modules and lets test fixtures monkeypatch this function without
    # triggering WeasyPrint's own imports.
    from weasyprint import HTML  # noqa: PLC0415  (intentional lazy import)

    del paper_size  # informational only; CSS @page owns the media box.
    return HTML(string=html).write_pdf()


__all__ = ["render_html", "html_to_pdf_bytes"]
