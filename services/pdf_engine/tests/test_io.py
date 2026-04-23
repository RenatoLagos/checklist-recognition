"""Tests for the atomic-write orchestrator ``render_page_to_path``.

WeasyPrint is monkeypatched at the module boundary so these tests stay
pure-Python and deterministic — the "never-orphan" invariant (ADR-027)
is the contract under test, not the real PDF byte stream (covered by
``test_smoke_pdf.py``).
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from daymark_pdf_engine import io as io_module
from daymark_pdf_engine.context import RenderItem
from daymark_pdf_engine.io import render_page_to_path


def _kwargs() -> dict[str, Any]:
    return {
        "template_title": "Hábitos",
        "template_subtitle": None,
        "template_language": "es",
        "paper_size": "A4",
        "items": [
            RenderItem(type="checkbox", label="Agua", position_index=0),
        ],
        "challenge_day": 1,
        "challenge_total": 30,
        "iso_date": date(2026, 4, 23),
        "display_date": "23 de abril de 2026",
    }


def test_render_page_to_path_success_writes_final_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: bytes land at ``{pdf_root}/{page_id}.pdf``."""

    # Stub WeasyPrint with a cheap byte-string so the test skips the
    # heavy binary layer — ``io`` only cares about orchestration.
    stub_bytes = b"%PDF-1.4\n%stub\n" + b"x" * 128
    monkeypatch.setattr(
        io_module,
        "html_to_pdf_bytes",
        lambda _html, _paper: stub_bytes,
    )

    page_id = uuid.uuid4()
    out = render_page_to_path(page_id=page_id, pdf_root=tmp_path, **_kwargs())

    assert out == tmp_path / f"{page_id}.pdf"
    assert out.exists()
    assert out.read_bytes() == stub_bytes


def test_render_page_to_path_creates_pdf_root_if_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing pdf_root is created transparently (``mkdir parents=True``)."""

    monkeypatch.setattr(
        io_module,
        "html_to_pdf_bytes",
        lambda _html, _paper: b"%PDF-1.4\n",
    )

    pdf_root = tmp_path / "nested" / "pdfs"
    assert not pdf_root.exists()

    page_id = uuid.uuid4()
    render_page_to_path(page_id=page_id, pdf_root=pdf_root, **_kwargs())

    assert pdf_root.is_dir()
    assert (pdf_root / f"{page_id}.pdf").is_file()


def test_render_page_to_path_cleans_up_temp_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never-orphan invariant: a failing render leaves NO ``.tmp-*`` file."""

    class BoomError(RuntimeError):
        pass

    def _raise(_html: str, _paper: str) -> bytes:
        raise BoomError("WeasyPrint exploded")

    monkeypatch.setattr(io_module, "html_to_pdf_bytes", _raise)

    page_id = uuid.uuid4()
    with pytest.raises(BoomError):
        render_page_to_path(
            page_id=page_id,
            pdf_root=tmp_path,
            **_kwargs(),
        )

    # Final file must NOT exist (render never succeeded).
    assert not (tmp_path / f"{page_id}.pdf").exists()
    # And the directory must contain no leftover ``.tmp-*`` stubs.
    leftovers = list(tmp_path.glob(".tmp-*.pdf"))
    assert leftovers == [], f"orphaned temp files: {leftovers}"


def test_render_page_to_path_cleans_up_when_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failure AFTER temp bytes hit disk still unlinks the temp file."""

    # Produce real bytes so the write happens…
    monkeypatch.setattr(
        io_module,
        "html_to_pdf_bytes",
        lambda _h, _p: b"%PDF-1.4\n" + b"x" * 64,
    )
    # …then fail the atomic rename.
    def _boom(src: str, dst: str) -> None:  # noqa: ARG001
        raise OSError("replace failed")

    monkeypatch.setattr(io_module.os, "replace", _boom)

    page_id = uuid.uuid4()
    with pytest.raises(OSError):
        render_page_to_path(
            page_id=page_id,
            pdf_root=tmp_path,
            **_kwargs(),
        )

    leftovers = list(tmp_path.glob(".tmp-*.pdf"))
    assert leftovers == []
    assert not (tmp_path / f"{page_id}.pdf").exists()


def test_render_page_to_path_overwrites_existing_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-renders are idempotent: the final path is overwritten in place."""

    page_id = uuid.uuid4()
    final = tmp_path / f"{page_id}.pdf"
    final.write_bytes(b"STALE-BYTES")

    fresh_bytes = b"%PDF-1.4\nFRESH"
    monkeypatch.setattr(
        io_module,
        "html_to_pdf_bytes",
        lambda _h, _p: fresh_bytes,
    )

    out = render_page_to_path(page_id=page_id, pdf_root=tmp_path, **_kwargs())

    assert out.read_bytes() == fresh_bytes
