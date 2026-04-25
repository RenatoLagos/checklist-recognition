"""PDF design variants — closed set of decorative styles.

The renderer ships three variants, all sharing the SAME page LAYOUT
(margins, header height, item row 10mm, checkbox 5mm, grid 1fr/auto)
locked in :mod:`._layout`. They differ ONLY in DECORATIVE CSS — colors,
fonts, weights, and decorative pseudo-elements.

**Critical invariant:** the scan_engine consumes ``roi.py`` bbox output
and that output is computed exclusively from the LAYOUT singleton. As
long as variants restrict themselves to non-dimensional CSS (``color``,
``font-family``, ``font-style``, ``font-weight``, decorative
``::before`` / ``::after`` glyphs, ``border`` style/width changes that
do not shift the geometry), bbox emission stays variant-agnostic. Any
variant that wants to change vertical row height MUST first push the
new dimension into ``PageLayout`` so ``roi.py`` and the CSS template
agree on the geometry — never inline a value at the variant level.

Variants:

* ``default`` — Liberation Sans, teal #1f4e5f accent. Current shipped
  look; identical pre/post the variant split.
* ``corporate`` — Liberation Sans, navy #1e3a5f accent, day-of-total
  in a tinted band, zebra item rows, single-line right-aligned dates,
  heavier footer rule.
* ``elegant`` — Liberation Serif (italic title), bordeaux #7a3c3c
  accent, italic-serif day-of-total, dotted item dividers, ornament
  glyph above the items list, italic-serif footer.

The module is intentionally tiny: a Literal alias, the immutable tuple
of valid values, and the default. The Literal is re-exported from the
package ``__init__`` so the API layer can declare its Pydantic field
type with ``from daymark_pdf_engine import PdfVariant`` and stay in
sync — a single source of truth for the wire-level enum and the
renderer-level dispatch key.
"""

from __future__ import annotations

from typing import Literal


PdfVariant = Literal["default", "corporate", "elegant"]
"""Closed set of PDF design variants the renderer accepts.

A new variant is a four-step ship: (1) add the literal here, (2) bump
:data:`PDF_VARIANTS`, (3) author ``templates/variants/<name>.css.j2``
extending ``_base.css.j2``, (4) extend the DB CHECK constraint via a
fresh Alembic migration. Skipping any of the four turns into a runtime
error somewhere — the renderer ``ValueError`` on unknown variant, the
CHECK constraint INSERT failure, or the Pydantic 422 — so the schema
stays internally consistent.
"""


PDF_VARIANTS: tuple[PdfVariant, ...] = ("default", "corporate", "elegant")
"""Immutable tuple of every valid :data:`PdfVariant` literal value.

Used by :func:`.render.render_html` for runtime validation (the renderer
loads CSS by template-path concatenation, so an unknown name would
explode inside Jinja with a confusing ``TemplateNotFound`` — pre-checking
against this tuple gives a clean ``ValueError`` instead). Tests also
iterate over it to assert that every variant produces a valid PDF.
"""


DEFAULT_VARIANT: PdfVariant = "default"
"""Backwards-compatible default — keeps the pre-variant render shape.

Every public renderer entry point declares ``variant: PdfVariant =
DEFAULT_VARIANT`` so callers that don't care (CLI tools, tests written
before the variant split) keep producing the original look. The DB
column ``templates.pdf_variant`` mirrors this default at the
``server_default`` level so existing rows seamlessly fall here without
a backfill.
"""


__all__ = ["PdfVariant", "PDF_VARIANTS", "DEFAULT_VARIANT"]
