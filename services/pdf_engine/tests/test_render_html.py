"""HTML-string tests for ``render_html`` — no WeasyPrint involvement.

These tests assert on the rendered HTML (substring checks) rather than
the eventual PDF bytes so they stay fast and deterministic. Covers spec
`pdf-content-a` (required regions) and `pdf-content-b` (blank
placeholders) at the template level.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** every
item renders as a checkbox. The previous mixed-type fixture and the
per-type placeholder assertions are gone with the type discriminator.
"""

from __future__ import annotations

from datetime import date

from daymark_pdf_engine.context import RenderItem, build_context
from daymark_pdf_engine.render import render_html


def _ctx(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "template_title": "Hábitos Diarios",
        "template_subtitle": "Rutina mañanera",
        "template_language": "es",
        "paper_size": "A4",
        "items": [
            RenderItem(label="Agua 2L", position_index=0),
            RenderItem(label="Reflexión", position_index=1),
            RenderItem(label="Pasos", position_index=2),
        ],
        "challenge_day": 7,
        "challenge_total": 30,
        "iso_date": date(2026, 4, 23),
        "display_date": "23 de abril de 2026",
    }
    base.update(overrides)
    return build_context(**base)  # type: ignore[arg-type]


def test_render_html_contains_title_and_subtitle() -> None:
    """Spec pdf-content-a requirement 1 + 2."""

    html = render_html(_ctx())
    assert "Hábitos Diarios" in html
    assert "Rutina mañanera" in html


def test_render_html_contains_day_of_total_spanish() -> None:
    """Spec pdf-content-a requirement 3 — 'Día 7 de 30'."""

    html = render_html(_ctx())
    assert "Día 7 de 30" in html


def test_render_html_contains_day_of_total_english() -> None:
    """English template renders 'Day 7 of 30'."""

    html = render_html(_ctx(template_language="en"))
    assert "Day 7 of 30" in html


def test_render_html_contains_iso_and_display_date() -> None:
    """Spec pdf-content-a requirement 4 — both dates present.

    Phase 2: dates render as two paragraphs — primary (human-readable)
    in ``.date-primary`` and ISO in ``.date-iso``. The middot
    separator + ``iso_date_label`` strong-tag pattern is gone.
    """

    html = render_html(_ctx())
    assert "2026-04-23" in html
    assert "23 de abril de 2026" in html
    # Phase 2: two-paragraph dates structure is wired.
    assert 'class="date-primary"' in html
    assert 'class="date-iso"' in html
    # The dropped ``iso_date_label`` key MUST NOT appear in the output —
    # if a regression re-introduces the "ISO:" prefix, this fires.
    assert "Fecha ISO" not in html
    assert "ISO date" not in html


def test_render_html_has_checkbox_placeholders() -> None:
    """Every item row renders as a checkbox (post-M7 checkbox-only polish)."""

    html = render_html(_ctx())
    # Every item carries the checkbox class — drives the CSS placeholder.
    # Three items in the fixture, three matches expected.
    assert html.count('class="item item--checkbox"') == 3
    # And the placeholder ``<span>`` itself is checkbox-tagged.
    assert "placeholder checkbox" in html
    # Removed types must not appear.
    assert "item--text" not in html
    assert "item--number" not in html
    assert "placeholder underline" not in html
    assert "placeholder number-box" not in html


def test_render_html_contains_qr_placeholder() -> None:
    """Spec pdf-content-b — reserved QR rectangle is present even in M5."""

    html = render_html(_ctx())
    assert 'class="qr-placeholder"' in html


def test_render_html_contains_footer_brand() -> None:
    """Spec pdf-content-a requirement 7 — minimal Daymark footer.

    Phase 2: the footer wordmark gets a small-caps treatment via CSS
    (``text-transform: uppercase`` + ``letter-spacing``). The string in
    i18n stays "Daymark"; the typographic transform is purely visual.
    """

    html = render_html(_ctx())
    assert "Daymark" in html
    # Phase 2 sanity: the small-caps rule ships in the embedded CSS.
    assert "text-transform: uppercase" in html


def test_render_html_drops_items_heading() -> None:
    """Phase 2: the ``<h2>{{ t.items_heading }}</h2>`` is gone.

    The thin rule above ``.items`` (``border-top``) replaces the explicit
    heading visually. If a regression re-introduces the ``<h2>``, the
    Spanish heading value or an actual ``<h2>`` element would appear.

    NOTE: the bare substring ``"Items"`` legitimately appears in CSS
    comments inside the embedded ``<style>`` block — we DON'T assert on
    that. The contract is that no ``<h2>`` element is rendered into the
    body and the user-facing heading string ``Ítems`` (es) is gone.
    """

    html = render_html(_ctx())
    # Spanish heading value that the en branch would also expose if used.
    assert "Ítems" not in html
    # And no ``<h2>`` anywhere in the rendered template.
    assert "<h2>" not in html
    assert "</h2>" not in html

    # English branch — re-render with template_language='en' to confirm
    # no items_heading string slips through there either.
    html_en = render_html(_ctx(template_language="en"))
    # The en value would have been "Items" in an ``<h2>``; the only
    # legitimate "Items" matches now live inside the CSS comment block,
    # so we check there's no ``<h2>`` (DOM-level).
    assert "<h2>" not in html_en
    assert "</h2>" not in html_en


def test_render_html_injects_css_into_style_block() -> None:
    """Packaged CSS is embedded so WeasyPrint sees it without link resolution."""

    html = render_html(_ctx())
    assert "<style>" in html
    # A sentinel rule from page.css — if the ``|safe`` injection breaks,
    # this assertion fires before the PDF ever diverges.
    assert ".qr-placeholder" in html


def test_render_html_emits_letter_page_rule_for_letter_paper() -> None:
    """Letter-sized templates get the inline ``@page size: Letter`` override."""

    html = render_html(_ctx(paper_size="Letter"))
    assert "size: Letter" in html


def test_render_html_no_letter_override_for_a4() -> None:
    """A4 is the default from page.css — no inline override emitted."""

    html = render_html(_ctx(paper_size="A4"))
    assert "size: Letter" not in html


def test_render_html_escapes_untrusted_title() -> None:
    """Autoescape is on — HTML in the title is escaped, not injected."""

    html = render_html(_ctx(template_title="<script>alert(1)</script>"))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_render_html_unknown_lang_renders_spanish() -> None:
    """ADR-028 end-to-end — unknown language picks the es dict."""

    html = render_html(_ctx(template_language="fr"))
    assert "Día 7 de 30" in html
    # And ``<html lang="...">`` reflects the resolved fallback.
    assert 'lang="es"' in html


def test_render_html_preserves_item_order() -> None:
    """Renderer iterates ``items`` in caller order — no re-sorting."""

    items = [
        RenderItem(label="BBBB", position_index=1),
        RenderItem(label="AAAA", position_index=0),
    ]
    html = render_html(_ctx(items=items))
    # Find positions of the labels in the HTML — ``BBBB`` should appear
    # before ``AAAA`` because the caller's order is preserved verbatim.
    assert html.index("BBBB") < html.index("AAAA")


# ----- M6 QR branches ---------------------------------------------------


def test_render_html_with_qr_data_uri() -> None:
    """Spec #473 — ``qr_data_uri`` truthy → ``<img class="qr-code">`` branch.

    Covers ADR-033: the ``|safe`` filter must prevent autoescape from
    mangling the base64 data URI. If someone removes ``|safe``, the
    substring assertion here fires because Jinja would HTML-entity-encode
    the colons/commas.
    """

    data_uri = "data:image/png;base64,AAAABBBBCCCC"
    html = render_html(_ctx(qr_data_uri=data_uri))

    assert 'class="qr-code"' in html
    assert data_uri in html
    # Placeholder branch MUST be absent when the img is rendered.
    assert 'class="qr-placeholder"' not in html


def test_render_html_without_qr_data_uri() -> None:
    """Spec #473 — ``qr_data_uri`` falsy → dotted placeholder branch.

    Unit tests + CLI previews rely on this fallback so they can render
    without round-tripping through ``encode_qr_png``.
    """

    html = render_html(_ctx())  # _ctx omits qr_data_uri — defaults to None

    assert 'class="qr-placeholder"' in html
    # The img tag must NOT appear when the URI is absent.
    assert 'class="qr-code"' not in html
