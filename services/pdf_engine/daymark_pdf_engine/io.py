"""Atomic filesystem orchestration for rendered PDFs.

This is the single public entry point that the API router hits: it
wires the pure pipeline (``build_context`` → ``render_html`` →
``html_to_pdf_bytes``) onto an atomic write to disk and guarantees the
"never-orphan" invariant — no half-written temp files survive a failed
render (see `M5 design render-api-b` / ADR-027).

Atomicity comes from writing to a temp filename under the same
directory as the final target, then ``os.replace`` which is a POSIX
rename (atomic when source + destination share a filesystem). On any
exception we best-effort unlink the temp and re-raise — the caller
sees the error it needs, and no stale file lingers.

Variant kwarg (Phase 4 / 3-PDF-variants): the orchestrator accepts a
``variant`` keyword that is threaded straight to ``render_html``. Other
behavior is unchanged — atomicity, the never-orphan invariant, and the
file-naming convention all hold across variants. The router reads
``template.pdf_variant`` from the DB and passes it down here.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from ._variants import DEFAULT_VARIANT, PdfVariant
from .context import build_context
from .render import html_to_pdf_bytes, render_html


def render_page_to_path(
    *,
    page_id: uuid.UUID,
    pdf_root: Path,
    variant: PdfVariant = DEFAULT_VARIANT,
    **context_kwargs: Any,
) -> Path:
    """Render a page to ``{pdf_root}/{page_id}.pdf`` atomically.

    Pipeline:
        ``build_context(**context_kwargs)`` → ``render_html`` →
        ``html_to_pdf_bytes`` → write to a temp file → ``os.replace``
        to the final path.

    Args:
        page_id: UUID that names the final file on disk. Used as the
            bare basename (``"{page_id}.pdf"``).
        pdf_root: Directory that holds every rendered PDF. Created with
            ``parents=True`` if missing.
        variant: Which design variant to render. Defaults to the
            backwards-compatible ``"default"`` so callers that predate
            the variant split keep producing the original look. The
            renderer raises :class:`ValueError` on an unknown variant
            (caught by the router and surfaced as a 500) — the DB
            CHECK constraint ``ck_templates_pdf_variant`` should catch
            this earlier on the write path.
        **context_kwargs: Forwarded verbatim to
            :func:`.context.build_context`. Must cover every required
            keyword argument that function declares.

    Returns:
        The ``Path`` of the final file on disk, equal to
        ``pdf_root / f"{page_id}.pdf"``.

    Raises:
        Exception: Propagates any failure from ``build_context``,
            ``render_html``, ``html_to_pdf_bytes``, or the write itself.
            The temp file is best-effort unlinked before re-raise so the
            filesystem never holds a half-written stub.
    """

    pdf_root.mkdir(parents=True, exist_ok=True)

    final_path = pdf_root / f"{page_id}.pdf"
    # Temp name uses a fresh uuid — NOT page_id — so concurrent re-
    # renders of the same page don't stomp on each other's half-written
    # artifact while also keeping the leading ``.tmp-`` prefix for
    # easy observability / cleanup tooling.
    tmp_path = pdf_root / f".tmp-{uuid.uuid4().hex}.pdf"

    try:
        context = build_context(**context_kwargs)
        html = render_html(context, variant=variant)
        pdf_bytes = html_to_pdf_bytes(html, context["paper_size"])
        tmp_path.write_bytes(pdf_bytes)
        # POSIX rename: atomic when tmp + final share a filesystem,
        # which they always do here (same parent directory).
        os.replace(tmp_path, final_path)
        return final_path
    except BaseException:
        # Best-effort cleanup — don't mask the original exception with
        # an unlink error. ``missing_ok=True`` covers the case where the
        # rename already consumed the temp file.
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


__all__ = ["render_page_to_path"]
