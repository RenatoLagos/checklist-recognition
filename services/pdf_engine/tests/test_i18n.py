"""Unit tests for the i18n dictionary + ``get_strings`` fallback.

These tests cover spec `i18n-a` / `i18n-b` at the renderer level and
pin ADR-028 (Spanish canonical fallback). They never import WeasyPrint
or Jinja — pure-Python only.
"""

from __future__ import annotations

from daymark_pdf_engine.i18n import DEFAULT_LANG, STRINGS, get_strings


def test_default_lang_is_spanish() -> None:
    """ADR-028: ``es`` is the canonical locale, not ``en``."""

    assert DEFAULT_LANG == "es"


def test_get_strings_returns_spanish_for_es() -> None:
    """The Spanish dict is returned verbatim when requested."""

    strings = get_strings("es")
    assert strings is STRINGS["es"]
    assert "Día" in strings["day_of_total"]


def test_get_strings_returns_english_for_en() -> None:
    """English dict is selectable via the canonical ``en`` code."""

    strings = get_strings("en")
    assert strings is STRINGS["en"]
    assert "Day" in strings["day_of_total"]


def test_get_strings_falls_back_to_spanish_for_unknown_lang() -> None:
    """Unknown codes resolve to the canonical ``es`` set (ADR-028)."""

    strings = get_strings("fr")
    assert strings is STRINGS["es"]


def test_get_strings_falls_back_for_none() -> None:
    """``None`` is accepted (ad-hoc pages without a template language)."""

    strings = get_strings(None)
    assert strings is STRINGS["es"]


def test_get_strings_falls_back_for_empty_string() -> None:
    """Empty-string language resolves to the fallback."""

    assert get_strings("") is STRINGS["es"]


def test_get_strings_never_raises() -> None:
    """Spec i18n-b: renderer MUST NOT raise on unknown languages."""

    # The function is total; explicit check for defensive-programming
    # regressions rather than exception-message content.
    get_strings("xx")  # does not raise


def test_i18n_key_parity_between_locales() -> None:
    """Design i18n-b: es + en must expose identical key sets."""

    assert set(STRINGS["es"].keys()) == set(STRINGS["en"].keys())


def test_all_spec_required_keys_present() -> None:
    """Spec i18n-a — the post-Phase-2 key contract is present in both locales.

    Post-M7 polish (ADR-039 promoted): ``text_hint`` and
    ``number_hint`` were removed alongside the type discriminator
    they served.

    Phase 2 polish: ``items_heading`` and ``iso_date_label`` were
    removed because the rendered template no longer emits an
    ``<h2>`` for the items section (a thin rule replaces it) and the
    dates render as two unlabelled lines (``.date-primary`` +
    ``.date-iso``). The remaining contract is 6 keys.

    NOTE: ``qr_alt`` is omitted from this required set on purpose —
    it's an a11y attribute on the QR ``<img>`` / ``<div>`` and isn't a
    visible-string contract.
    """

    required_keys = {
        "day_of_total",
        "date_label",
        "qr_placeholder_label",
        "footer_brand",
        "checkbox_hint",
        "generated_label",
    }
    for lang in ("es", "en"):
        missing = required_keys - set(STRINGS[lang].keys())
        assert not missing, f"{lang} missing keys: {missing}"
