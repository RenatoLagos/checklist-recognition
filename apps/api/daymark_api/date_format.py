"""Date formatting helpers — kept BE-side to mirror FE ``apps/web/lib/datetime.ts``.

The literal ``"Friday 1 May 2026"`` format is the locked title format for
both the page-card UI and the rendered PDF. Owning the formatter on both
sides means no localization drift between what the user sees in the
browser and what gets printed.

Implementation is locale-free (hard-coded English month/weekday names) so
the output is stable regardless of the container's ``LANG``/``LC_*``
environment. Avoids ``strftime("%A %B")`` which inherits whatever locale
the host happens to set.
"""

from __future__ import annotations

from datetime import date

_WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

# Index 0 is unused so ``date.month`` (1..12) maps directly.
_MONTHS: tuple[str, ...] = (
    "",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def format_page_date_title(iso_date: date) -> str:
    """Render an ISO date as ``"Friday 1 May 2026"``.

    Format: ``<Weekday> <day> <Month> <year>`` — weekday in English,
    day-numeric (no leading zero), month in English (capitalized),
    year-numeric, single space separators, no comma after the weekday.

    Mirrors ``formatPageDateTitle`` in ``apps/web/lib/datetime.ts``.
    """

    return (
        f"{_WEEKDAYS[iso_date.weekday()]} "
        f"{iso_date.day} "
        f"{_MONTHS[iso_date.month]} "
        f"{iso_date.year}"
    )


__all__ = ["format_page_date_title"]
