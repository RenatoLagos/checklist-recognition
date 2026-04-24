"""Hardcoded translation dictionary for rendered PDFs.

Spanish (``es``) is the canonical locale: strings are authored in Spanish
first, and any unknown / missing language falls back to ``es`` rather than
English (see ADR-028 and M5 design `i18n-dict-b`).

The module is intentionally pure — no logging, no I/O — so tests can
import it in isolation and upstream callers decide whether to log a
fallback event.

The ``STRINGS`` table is a ``Final[Mapping[...]]``; callers MUST NOT
mutate it. The ``Mapping`` interface (not ``dict``) is the returned type
to keep that contract at the type level.
"""

from __future__ import annotations

from typing import Final, Mapping

# Canonical locale. Unknown / None inputs resolve to this one.
DEFAULT_LANG: Final[str] = "es"

# Full translation table. Keep key sets identical across all locales —
# `tests/test_i18n.py::test_i18n_key_parity` enforces it so a missing
# translation can never silently fall back to the Spanish copy at render
# time.
STRINGS: Final[Mapping[str, Mapping[str, str]]] = {
    "es": {
        "day_of_total": "Día {n} de {m}",
        "date_label": "Fecha",
        "iso_date_label": "Fecha ISO",
        "items_heading": "Ítems",
        "qr_placeholder_label": "Código QR",
        "qr_alt": "Código QR de la página",
        "footer_brand": "Daymark",
        "checkbox_hint": "Marcá",
        "text_hint": "Escribí",
        "number_hint": "Anotá un número",
        "generated_label": "Generado",
    },
    "en": {
        "day_of_total": "Day {n} of {m}",
        "date_label": "Date",
        "iso_date_label": "ISO date",
        "items_heading": "Items",
        "qr_placeholder_label": "QR code",
        "qr_alt": "Page QR code",
        "footer_brand": "Daymark",
        "checkbox_hint": "Check",
        "text_hint": "Write",
        "number_hint": "Enter a number",
        "generated_label": "Generated",
    },
}


def get_strings(lang: str | None) -> Mapping[str, str]:
    """Return the i18n dict for ``lang`` or the canonical fallback.

    The function is total: it NEVER raises. Unknown codes (``"fr"``), empty
    strings, and ``None`` all resolve to ``STRINGS[DEFAULT_LANG]``.

    Args:
        lang: A two-letter language code, typically from
            ``template.language``. May be ``None`` for ad-hoc pages that
            lack a template context.

    Returns:
        A mapping from i18n keys to localized strings. The returned
        mapping is read-only (a view into ``STRINGS``); callers MUST NOT
        mutate it.
    """

    if not lang or lang not in STRINGS:
        return STRINGS[DEFAULT_LANG]
    return STRINGS[lang]


__all__ = ["DEFAULT_LANG", "STRINGS", "get_strings"]
