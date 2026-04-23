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

The page stylesheet ships alongside the Jinja template and is loaded
once at import time via :mod:`importlib.resources`. Injecting it as a
context variable (``css|safe``) sidesteps ``<link rel="stylesheet">``
path resolution inside WeasyPrint.
"""

from __future__ import annotations

from importlib import resources
from typing import Any

from jinja2 import Environment, PackageLoader

# Module-level Jinja environment — thread-safe and cheap to reuse across
# renders. Creating a fresh Environment per request is wasteful and also
# churns the internal template cache.
#
# ``autoescape=True`` is unconditional on purpose: the single template we
# ship is ``page.html.j2`` (``.j2`` suffix). Using ``select_autoescape``
# with the default extension list would NOT match ``.j2`` and would
# silently disable HTML escaping — letting untrusted ``template.title``,
# ``template.subtitle``, and item labels inject script tags into the
# PDF. Forcing ``True`` is simpler than adding ``.html.j2`` to the
# matcher and removes the foot-gun entirely.
_JINJA_ENV = Environment(
    loader=PackageLoader("daymark_pdf_engine", "templates"),
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)

# Load CSS once as a package resource. This works identically under
# editable + wheel installs — no pathlib-relative-to-__file__ required.
_PAGE_CSS: str = resources.files("daymark_pdf_engine.templates").joinpath(
    "page.css",
).read_text(encoding="utf-8")


def render_html(context: dict[str, Any]) -> str:
    """Render the printable page template to an HTML string.

    Injects the packaged CSS as ``context["css"]`` before rendering so
    the template can embed it in a ``<style>`` block. The caller's
    ``context`` is NOT mutated — we build a shallow copy.

    Args:
        context: Dict produced by :func:`.context.build_context`. MUST
            include the keys that template relies on (``title``,
            ``items``, ``t``, ``day_of_total``, ``lang``,
            ``paper_size``, ``iso_date``, ``display_date``).

    Returns:
        The rendered HTML document as a string. Suitable input for
        :func:`html_to_pdf_bytes`.
    """

    template = _JINJA_ENV.get_template("page.html.j2")
    # Shallow copy + inject the stylesheet so callers don't see the
    # ``css`` key appearing in their dict after a render.
    merged: dict[str, Any] = {**context, "css": _PAGE_CSS}
    return template.render(**merged)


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
