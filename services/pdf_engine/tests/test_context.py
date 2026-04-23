"""Unit tests for ``build_context`` — pure context builder.

These tests pin the shape of the dict the Jinja template consumes. They
don't import WeasyPrint or Jinja.
"""

from __future__ import annotations

from datetime import date

from daymark_pdf_engine.context import RenderItem, build_context


def _minimal_kwargs(**overrides: object) -> dict[str, object]:
    """Shared minimal valid payload — individual tests override fields."""

    base: dict[str, object] = {
        "template_title": "Hábitos Diarios",
        "template_subtitle": "Rutina mañanera",
        "template_language": "es",
        "paper_size": "A4",
        "items": [
            RenderItem(type="checkbox", label="Agua 2L", position_index=0),
            RenderItem(type="text", label="Reflexión", position_index=1),
            RenderItem(type="number", label="Pasos", position_index=2),
        ],
        "challenge_day": 7,
        "challenge_total": 30,
        "iso_date": date(2026, 4, 23),
        "display_date": "23 de abril de 2026",
    }
    base.update(overrides)
    return base


def test_build_context_returns_expected_shape() -> None:
    """Every key downstream templates depend on is populated."""

    ctx = build_context(**_minimal_kwargs())  # type: ignore[arg-type]

    expected_keys = {
        "t",
        "lang",
        "title",
        "subtitle",
        "items",
        "paper_size",
        "day_of_total",
        "iso_date",
        "display_date",
    }
    assert expected_keys <= ctx.keys()


def test_build_context_preformats_day_of_total_es() -> None:
    """Spanish 'Día N de M' is interpolated in ``build_context``, not Jinja."""

    ctx = build_context(**_minimal_kwargs())  # type: ignore[arg-type]
    assert ctx["day_of_total"] == "Día 7 de 30"


def test_build_context_preformats_day_of_total_en() -> None:
    """English template swaps to 'Day N of M'."""

    ctx = build_context(**_minimal_kwargs(template_language="en"))  # type: ignore[arg-type]
    assert ctx["day_of_total"] == "Day 7 of 30"


def test_build_context_handles_none_total_days() -> None:
    """Ad-hoc pages with no challenge render '?' for total_days."""

    ctx = build_context(**_minimal_kwargs(challenge_total=None))  # type: ignore[arg-type]
    assert ctx["day_of_total"] == "Día 7 de ?"


def test_build_context_unknown_lang_falls_back_to_es() -> None:
    """ADR-028 — unknown language resolves both strings and ``lang`` to es."""

    ctx = build_context(**_minimal_kwargs(template_language="fr"))  # type: ignore[arg-type]
    assert ctx["lang"] == "es"
    assert ctx["day_of_total"].startswith("Día")


def test_build_context_none_lang_falls_back_to_es() -> None:
    """``None`` language (ad-hoc pages) resolves to canonical es."""

    ctx = build_context(**_minimal_kwargs(template_language=None))  # type: ignore[arg-type]
    assert ctx["lang"] == "es"


def test_build_context_iso_date_is_isoformat_string() -> None:
    """``iso_date`` is emitted as the string ``YYYY-MM-DD``, not a date obj."""

    ctx = build_context(**_minimal_kwargs())  # type: ignore[arg-type]
    assert ctx["iso_date"] == "2026-04-23"


def test_build_context_does_not_mutate_items() -> None:
    """Items list is forwarded by reference — no re-sort, no filter."""

    items = [
        RenderItem(type="number", label="B", position_index=1),
        RenderItem(type="checkbox", label="A", position_index=0),
    ]
    ctx = build_context(**_minimal_kwargs(items=items))  # type: ignore[arg-type]
    # Caller-ordered list is preserved verbatim (no re-sort here).
    assert [i.label for i in ctx["items"]] == ["B", "A"]
