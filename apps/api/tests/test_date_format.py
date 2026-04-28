"""Unit tests for ``daymark_api.date_format.format_page_date_title``.

The output format is locked to ``"Friday 1 May 2026"`` — verbatim, with
the day number un-padded and the month name capitalized. These tests
guard against three classes of regression:

1. Locale drift (someone replaces the hard-coded names with ``strftime``
   and the container's ``LANG`` happens to be ``es_AR``).
2. Off-by-one weekday or month indexing.
3. Subtle separator changes (comma after the weekday, leading zero on
   the day, lowercased month).
"""

from __future__ import annotations

from datetime import date

from daymark_api.date_format import format_page_date_title


def test_format_known_friday_in_may() -> None:
    """The locked example: 2026-05-01 is a Friday and renders verbatim."""

    assert format_page_date_title(date(2026, 5, 1)) == "Friday 1 May 2026"


def test_format_each_weekday() -> None:
    """Walk one full week and confirm every weekday name is correct."""

    expected = [
        (date(2026, 4, 27), "Monday"),
        (date(2026, 4, 28), "Tuesday"),
        (date(2026, 4, 29), "Wednesday"),
        (date(2026, 4, 30), "Thursday"),
        (date(2026, 5, 1), "Friday"),
        (date(2026, 5, 2), "Saturday"),
        (date(2026, 5, 3), "Sunday"),
    ]
    for d, weekday in expected:
        out = format_page_date_title(d)
        assert out.startswith(weekday + " "), (
            f"Expected weekday {weekday!r} at start of {out!r} for {d}"
        )


def test_format_each_month() -> None:
    """Pick one date in each month, confirm every month name is correct."""

    expected = [
        (date(2026, 1, 15), "January"),
        (date(2026, 2, 15), "February"),
        (date(2026, 3, 15), "March"),
        (date(2026, 4, 15), "April"),
        (date(2026, 5, 15), "May"),
        (date(2026, 6, 15), "June"),
        (date(2026, 7, 15), "July"),
        (date(2026, 8, 15), "August"),
        (date(2026, 9, 15), "September"),
        (date(2026, 10, 15), "October"),
        (date(2026, 11, 15), "November"),
        (date(2026, 12, 15), "December"),
    ]
    for d, month in expected:
        out = format_page_date_title(d)
        assert f" {month} " in out, (
            f"Expected month {month!r} in {out!r} for {d}"
        )


def test_day_has_no_leading_zero() -> None:
    """The locked format wants ``"1"``, not ``"01"`` — un-padded day."""

    out = format_page_date_title(date(2026, 5, 1))
    assert " 1 " in out, f"Day must be un-padded; got {out!r}"


def test_no_comma_after_weekday() -> None:
    """``en-GB`` locale would inject ``"Friday, 1 May 2026"`` with a comma."""

    assert "," not in format_page_date_title(date(2026, 5, 1))


def test_year_renders_numeric() -> None:
    """A 4-digit year ends the string."""

    assert format_page_date_title(date(2026, 5, 1)).endswith("2026")
    assert format_page_date_title(date(2099, 12, 31)).endswith("2099")
