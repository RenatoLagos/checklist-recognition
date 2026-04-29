"""BackgroundTask orchestrator for the scan pipeline (M7 Phase 3 + Path C).

The router's ``POST /api/v1/scans`` handler returns 202 immediately
after persisting the upload to disk + inserting a ``pending`` row in
``scans``. The actual CV work runs out-of-band via FastAPI's
:class:`fastapi.BackgroundTasks`, which calls :func:`process_scan_task`
AFTER the response has already shipped to the client. The frontend
polls ``GET /api/v1/scans/{id}`` to discover when the task finishes.

Path C update — VLM classifier
------------------------------

The classical OpenCV/Otsu classifier (see
:mod:`daymark_scan_engine.checkbox`) was replaced by Anthropic Claude
Haiku 4.5 vision because real photos misclassified roughly half the
time under field lighting. The pipeline now:

* Decodes the QR via :func:`daymark_scan_engine.process_scan` (first
  pass, no roi_map / no classification — just QR + alignment for
  validation that the page is one of ours).
* Resolves the decoded ``pid`` to a :class:`PageInstance`.
* Sends the original photo bytes plus an ordered list of the page's
  template items to :func:`daymark_scan_engine.classify_via_vlm`.
* Persists the returned ``raw_cv`` (carrying ``source: 'vlm'`` per
  item) and flips the row to ``completed``.

The VLM emits a binary ``filled`` / ``empty`` decision per item — the
classical ``"ambiguous"`` value is no longer produced. ``needs_review``
is therefore reachable only when the VLM happens to mark every item
the same way as ambiguous (which it doesn't). We keep the
``needs_review`` branch in place for future flag flips (e.g. confidence
thresholding) but in practice the path returns ``completed``.

If the VLM call fails (network, missing key, rate limit), we mark the
scan ``failed`` with ``error='vlm_unavailable'``. Per spec there is NO
fallback to the classical classifier — the whole point of Path C is
that the classical path is unreliable.

Why not Celery / RQ?
--------------------

Single-user v1 doesn't have the concurrency to justify a real queue.
:class:`BackgroundTasks` is the smallest design that meets the spec
(async-by-design, no synchronous CV blocking the upload response).
The known limitation — uvicorn restart leaves in-flight rows stuck at
``processing_status='processing'`` forever — is accepted in spec
``background-task-processing-c`` (``Stuck processing row``). A real
worker is post-M7 work.

Session lifecycle
-----------------

The HTTP request session has been closed by the time this task runs
(FastAPI tears it down after the response is written). The task
opens its own :class:`AsyncSession` via the module-level
:data:`AsyncSessionLocal` factory (the same factory the request
dependency uses, but invoked manually). Using an ``async with`` block
guarantees the connection is returned to the pool even if the CV
pipeline throws — see spec ``background-task-processing-c``
(``BackgroundTask Isolation``).

Authorization
-------------

The QR's decoded ``pid`` may resolve to a page owned by a different
user (a forged QR, or a user uploading another user's printout). The
task MUST cross-check ``page_instance.challenge.user_id`` against
``scan.uploaded_by_user_id`` and FAIL with ``error='qr_unknown_page'``
when they don't match. Writing CV results to a foreign user's page
would be a critical authorization breach (spec
``cross-user-guardrails-b`` / ``QR-Decoded PID Mismatch → Failure``).

Error envelope
--------------

Every failure mode collapses into a stable error code (the strings the
GET endpoint surfaces verbatim under ``ScanReadResponse.error``):

* ``qr_not_detected`` — pyzbar found 0 codes.
* ``qr_unknown_page`` — decoded pid resolves to no page OR to a page
  owned by a different user.
* ``cv_no_signal`` — catastrophic alignment failure or unexpected
  exception in the upstream QR/align pipeline.
* ``vlm_unavailable`` (Path C) — the Anthropic SDK call raised. Network
  blip, missing API key, rate-limit denial, or a 5xx from the
  Anthropic side all funnel here. The FE renders this with a "try
  again" prompt; no retry happens server-side.

A scan whose CV completed but every classification came back
``ambiguous`` is NOT a failure — it's flagged ``processing_status=
'needs_review'`` so the user can manually correct the values via the
PATCH /confirm endpoint. The raw_cv is still populated. (Path C
typically returns binary values; ``needs_review`` is now mostly
historical.)
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from daymark_scan_engine import (
    ClassifierResult,
    ItemForClassification,
    ScanResult,
    classify_via_vlm,
    process_scan,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from daymark_api.core.db import AsyncSessionLocal
from daymark_api.models.challenge import Challenge
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.scan import Scan
from daymark_api.models.template_item import TemplateItem

logger = logging.getLogger(__name__)


# Re-export the SCAN_ROOT path so tests + the lifespan handler share a
# single source of truth. The router module also reads this constant at
# import time so an env override applied before either module loads
# percolates to both.
SCAN_ROOT: Path = Path(os.environ.get("DAYMARK_SCAN_ROOT", "/app/data/scans"))


async def process_scan_task(
    scan_id: UUID,
    *,
    session: AsyncSession | None = None,
) -> None:
    """Drive a single scan from ``pending`` to a terminal status.

    Idempotent: if the row is already in ``processing`` /  ``completed``
    / ``failed`` / ``needs_review``, the task no-ops. This is a guard
    against the (uncommon) case where ``add_task`` is called twice for
    the same scan_id — better than corrupting the DB row.

    Steps (mirroring spec ``background-task-processing-a``, updated
    for Path C):

    1. Open a fresh :class:`AsyncSession` (or use the injected one).
    2. Load the scan row; bail if status != 'pending'.
    3. Set status = 'processing', commit.
    4. Read image bytes from disk.
    5. Call ``scan_engine.process_scan`` (first pass — no roi_map,
       no classification; this only decodes the QR + sanity-checks
       alignment).
    6. On QR failure: persist failed status + error, return.
    7. Resolve decoded pid → :class:`PageInstance` joined to
       :class:`Challenge` for cross-user check.
    8. On cross-user / unknown pid: persist failed status + error,
       return.
    9. Pin ``scan.page_instance_id``.
    10. Load the page's active template_items (label + id). No
        roi_map — the VLM looks at the whole page, not crops.
    11. Call ``scan_engine.classify_via_vlm`` with the original photo
        bytes and the ordered item list. On VLM failure persist
        ``error='vlm_unavailable'`` and return.
    12. Persist ``raw_cv``, ``processed_at``, and the terminal status
        (``completed`` / ``needs_review``).

    Args:
        scan_id: UUIDv7 of the scans row to process.
        session: Optional pre-opened session. Tests inject the savepoint-
            wrapped session so direct invocation observes the same
            transaction state the request handlers wrote. Production
            callers (FastAPI BackgroundTasks) leave this None — the task
            opens its own session via :data:`AsyncSessionLocal`.
    """

    if session is not None:
        # Test-injection path: the caller controls the session lifecycle.
        # We still wrap the pipeline in the same try/except safety net so
        # behavior matches production.
        try:
            await _run_pipeline(session, scan_id)
        except Exception:  # noqa: BLE001
            logger.exception(
                "Unhandled exception in process_scan_task scan_id=%s", scan_id,
            )
            await _mark_failed(session, scan_id, "cv_no_signal")
        return

    async with AsyncSessionLocal() as own_session:
        try:
            await _run_pipeline(own_session, scan_id)
        except Exception:  # noqa: BLE001 — final safety net
            # Any uncaught exception inside _run_pipeline is a programming
            # bug, not a CV failure mode. We mark the scan as failed with
            # the catch-all `cv_no_signal` code so the FE polling loop
            # eventually gets a definitive answer instead of being stuck
            # on `processing` forever (spec
            # `background-task-processing-c` -> Unhandled CV exception).
            logger.exception(
                "Unhandled exception in process_scan_task scan_id=%s", scan_id,
            )
            await _mark_failed(own_session, scan_id, "cv_no_signal")


async def _run_pipeline(session: AsyncSession, scan_id: UUID) -> None:
    """Execute the documented step sequence on ``session``.

    Split out from :func:`process_scan_task` so the outer try/except
    safety net stays a thin wrapper — every step inside has its own
    targeted error handling but anything that genuinely escapes lands
    on the catch-all in the parent.
    """

    scan = await session.get(Scan, scan_id)
    if scan is None:
        # Already deleted out-of-band (the row vanished between the HTTP
        # 202 returning and this task starting). Nothing to do.
        logger.warning("process_scan_task: scan_id=%s row missing", scan_id)
        return

    # Idempotent guard: only run on freshly-pending rows. A second
    # invocation on the same scan_id is a no-op.
    if scan.processing_status != "pending":
        logger.info(
            "process_scan_task: scan_id=%s status=%s (skipping)",
            scan_id,
            scan.processing_status,
        )
        return

    # Step 3: flip to processing so polling clients see the in-flight
    # state. Short transaction — release the row immediately so the FE's
    # GET /scans/{id} doesn't read a phantom-locked row mid-CV.
    scan.processing_status = "processing"
    await session.commit()

    # Step 4: read the image from disk. Path-traversal already enforced
    # by the upload endpoint (server constructs from scan_id only); the
    # column is treated as a "has the upload completed?" flag, not a
    # source of truth for the path.
    image_path = SCAN_ROOT / f"{scan.id}.jpg"
    try:
        image_bytes = image_path.read_bytes()
    except FileNotFoundError:
        logger.exception("Image missing on disk for scan_id=%s", scan_id)
        await _mark_failed(session, scan_id, "cv_no_signal")
        return

    # Step 5: first pass — decode the QR + align without classification
    # (we don't know the roi_map yet because we don't know the page).
    first_pass: ScanResult = process_scan(
        image_bytes,
        expected_pid=None,
        roi_map=None,
    )

    # Step 6: QR failure modes → persist + return.
    if "qr_not_detected" in first_pass.errors:
        await _mark_failed(session, scan_id, "qr_not_detected")
        return
    if "unsupported_schema" in first_pass.errors:
        # Spec maps this to qr_not_detected (same UX semantics: the QR
        # we found isn't ours). Stable error vocab keeps the FE
        # i18n simple.
        await _mark_failed(session, scan_id, "qr_not_detected")
        return
    if first_pass.decoded_pid is None:
        # Defensive: scan_engine should have already populated an error
        # token if the pid is None. Treat as cv_no_signal so the row
        # exits the processing state.
        await _mark_failed(session, scan_id, "cv_no_signal")
        return
    if "alignment_failed" in first_pass.errors:
        await _mark_failed(session, scan_id, "cv_no_signal")
        return

    # Step 7: resolve decoded pid → PageInstance joined to Challenge
    # so we can verify the page is owned by the same user that uploaded
    # the scan.
    try:
        decoded_pid_uuid = UUID(first_pass.decoded_pid)
    except ValueError:
        # Decoded pid wasn't a valid UUID — schema drift in the QR.
        await _mark_failed(session, scan_id, "qr_unknown_page")
        return

    page_stmt = (
        select(PageInstance)
        .join(Challenge, Challenge.id == PageInstance.challenge_id)
        .where(
            PageInstance.id == decoded_pid_uuid,
            Challenge.user_id == scan.uploaded_by_user_id,
        )
        .options(selectinload(PageInstance.template))
    )
    page = (await session.execute(page_stmt)).scalar_one_or_none()
    if page is None:
        # Either the pid doesn't exist OR it belongs to a different
        # user. Both are surfaced as the same code so the FE can't
        # distinguish "wrong page" from "another user's page" — that
        # information would leak existence (consistent with the 404
        # rule on every other cross-user denial).
        await _mark_failed(session, scan_id, "qr_unknown_page")
        return

    # Step 9: pin the resolved page_id. Don't commit yet — we want the
    # raw_cv + final status to land in the same transaction so a CV
    # crash doesn't leave a half-resolved row.
    scan.page_instance_id = page.id

    # Step 10: load the page's active template_items in rendering order.
    # Path C dropped the roi_map machinery — the VLM looks at the whole
    # page, not per-checkbox crops, so all we need is (id, label) for
    # each item. We sort by ``position_index`` so the VLM sees items in
    # the same vertical order they appear on the printed page (more
    # robust grounding when two labels are similar).
    items_stmt = (
        select(TemplateItem)
        .where(
            TemplateItem.template_id == page.template_id,
            TemplateItem.is_active.is_(True),
        )
        .order_by(TemplateItem.position_index)
    )
    items = (await session.execute(items_stmt)).scalars().all()

    vlm_items = [
        ItemForClassification(id=str(item.id), label=item.label)
        for item in items
    ]

    # Step 11: VLM classification. Failures here (network, missing
    # API key, rate limit, server error) all collapse to the
    # ``vlm_unavailable`` error code so the FE polling loop has a
    # stable string to localize.
    try:
        vlm_result: ClassifierResult = classify_via_vlm(
            image_bytes,
            vlm_items,
        )
    except Exception:  # noqa: BLE001 — VLM call is the entire CV step
        logger.exception(
            "classify_via_vlm failed for scan_id=%s page_id=%s "
            "(items=%d)",
            scan_id,
            page.id,
            len(vlm_items),
        )
        await _mark_failed(session, scan_id, "vlm_unavailable")
        return

    raw_cv = vlm_result.raw_cv

    # Sanity-check log when the model produced nothing useful — almost
    # always means a bad photo (occluded page, extreme blur). The scan
    # still completes so the user can see the empty review screen
    # rather than an opaque failure.
    if vlm_items and not raw_cv:
        logger.warning(
            "VLM returned no items for scan_id=%s page_id=%s — bad photo?",
            scan_id,
            page.id,
        )

    # Step 12: persist raw_cv + final status. The VLM emits binary
    # ``filled`` / ``empty`` so the legacy ``ambiguous`` branch never
    # fires under Path C; we keep the check for forward-compatibility
    # if we ever route through a confidence floor.
    if raw_cv and all(v.get("value") == "ambiguous" for v in raw_cv.values()):
        terminal_status = "needs_review"
    else:
        terminal_status = "completed"

    scan.raw_cv = raw_cv
    scan.processed_at = datetime.now(tz=timezone.utc)
    scan.processing_status = terminal_status
    await session.commit()


async def _mark_failed(
    session: AsyncSession,
    scan_id: UUID,
    error_code: str,
) -> None:
    """Set the scan's status to ``failed`` with a stable ``error_code``.

    Used by every CV-side failure path so the wire shape is uniform —
    the FE polling loop sees ``{processing_status: "failed", error:
    "<code>"}`` and looks up the localized message by the code.

    Note on partial state: callers MAY have set ``scan.page_instance_id``
    earlier in the pipeline (step 9) before discovering a downstream
    failure. We deliberately do NOT rollback those writes — clearing
    the pending state would also blow away unrelated session changes
    in test fixtures that share the savepoint. Instead we explicitly
    null out ``page_instance_id`` here so the failed row is consistent
    with the spec invariant ``page_instance_id IS NULL`` on failure.
    """

    scan = await session.get(Scan, scan_id)
    if scan is None:
        # Vanished out-of-band; nothing to fail.
        return
    scan.processing_status = "failed"
    scan.error = error_code
    scan.page_instance_id = None
    scan.raw_cv = None
    scan.processed_at = datetime.now(tz=timezone.utc)
    await session.commit()


__all__ = ["SCAN_ROOT", "process_scan_task"]
