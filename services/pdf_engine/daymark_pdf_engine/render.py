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

The page stylesheet is split into a layout-only base
(``_base.css.j2``) plus per-variant decorative overrides under
``templates/variants/<name>.css.j2``. ``render_html`` resolves the
variant CSS, which inherits from the base via ``{% extends %}`` and
fills the ``decorative`` block. The base interpolates dimensions from
the canonical ``LAYOUT`` singleton (``_layout.py``) — the single source
of truth for page geometry consumed by both ``roi.py`` (bbox emitter)
and the CSS template. Rendering the CSS via Jinja is cheap (kilobytes
of text, microseconds) and removes the silent-drift trap of duplicated
dimension constants. The rendered CSS string is injected into
``page.html.j2`` via ``{{ css|safe }}``; the ``|safe`` filter is
required because Jinja's autoescape would otherwise mangle the CSS
punctuation.

Variants share the SAME layout (margins, header, item row 10mm,
checkbox 5mm, grid 1fr/auto) — they differ ONLY in decorative CSS
(colors, fonts, weights, decorative pseudo-elements). The scan_engine
consumes ``roi.py`` output that is computed from LAYOUT alone, so it
operates identically across variants without knowing which one was
rendered.
"""

from __future__ import annotations

from typing import Any

from jinja2 import Environment, PackageLoader

from ._layout import LAYOUT
from ._variants import DEFAULT_VARIANT, PDF_VARIANTS, PdfVariant

# Module-level Jinja environment — thread-safe and cheap to reuse across
# renders. Creating a fresh Environment per request is wasteful and also
# churns the internal template cache.
#
# ``autoescape=True`` is unconditional on purpose: the templates we ship
# are ``page.html.j2`` and the ``*.css.j2`` family (``.j2`` suffix).
# Using ``select_autoescape`` with the default extension list would NOT
# match ``.j2`` and would silently disable HTML escaping — letting
# untrusted ``template.title``, ``template.subtitle``, and item labels
# inject script tags into the PDF. Forcing ``True`` is simpler than
# adding the extensions to the matcher and removes the foot-gun
# entirely.
#
# For the CSS templates, autoescape is harmless: all interpolated values
# come from ``LAYOUT`` (floats), never from user input, and CSS doesn't
# carry ``<`` / ``>`` / ``&`` characters in our stylesheets. The output
# is injected via ``|safe`` into the HTML wrapper anyway.
_JINJA_ENV = Environment(
    loader=PackageLoader("daymark_pdf_engine", "templates"),
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_html(
    context: dict[str, Any],
    *,
    variant: PdfVariant = DEFAULT_VARIANT,
) -> str:
    """Render the printable page template to an HTML string.

    Resolves ``variants/<variant>.css.j2`` (which inherits from
    ``_base.css.j2``), renders it with the canonical ``LAYOUT``
    singleton (single source of truth for page dimensions — see
    ``_layout.py``), and injects the resulting CSS string as
    ``context["css"]`` before rendering ``page.html.j2``. The caller's
    ``context`` is NOT mutated — we build a shallow copy.

    Args:
        context: Dict produced by :func:`.context.build_context`. MUST
            include the keys that template relies on (``title``,
            ``items``, ``t``, ``day_of_total``, ``lang``,
            ``paper_size``, ``iso_date``, ``display_date``).
        variant: Which design variant to render. Defaults to the
            backwards-compatible ``"default"`` so callers that predate
            the variant split keep producing the original look.

    Returns:
        The rendered HTML document as a string. Suitable input for
        :func:`html_to_pdf_bytes`.

    Raises:
        ValueError: When ``variant`` is not in :data:`PDF_VARIANTS`.
            Pre-checked here (rather than letting Jinja throw
            ``TemplateNotFound``) so the error message is actionable.
    """

    # Pre-validate the variant name so an unknown value produces a
    # clean error instead of Jinja's ``TemplateNotFound`` from the
    # ``variants/<unknown>.css.j2`` lookup. The DB CHECK constraint
    # ``ck_templates_pdf_variant`` should catch this earlier on the
    # write path, but the renderer also sees CLI / test inputs that
    # never touch the DB.
    if variant not in PDF_VARIANTS:
        raise ValueError(
            f"Unknown PDF variant: {variant!r}; expected one of {PDF_VARIANTS}"
        )

    css_template = _JINJA_ENV.get_template(f"variants/{variant}.css.j2")
    css_text = css_template.render(layout=LAYOUT)

    html_template = _JINJA_ENV.get_template("page.html.j2")
    # Shallow copy + inject the stylesheet so callers don't see the
    # ``css`` key appearing in their dict after a render. ``variant`` is
    # threaded through too so future variant-aware HTML (e.g. a body
    # class hook) can use it without another renderer signature change.
    merged: dict[str, Any] = {**context, "css": css_text, "variant": variant}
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
