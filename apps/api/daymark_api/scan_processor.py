"""BackgroundTask orchestrator for the scan pipeline (M7 Phase 3).

The router's ``POST /api/v1/scans`` handler returns 202 immediately
after persisting the upload to disk + inserting a ``pending`` row in
``scans``. The actual CV work runs out-of-band via FastAPI's
:class:`fastapi.BackgroundTasks`, which calls :func:`process_scan_task`
AFTER the response has already shipped to the client. The frontend
polls ``GET /api/v1/scans/{id}`` to discover when the task finishes.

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
* ``cv_no_signal`` — catastrophic CV failure (alignment crashed,
  unexpected exception, image format unreadable).

A scan whose CV completed but every classification came back
``ambiguous`` is NOT a failure — it's flagged ``processing_status=
'needs_review'`` so the user can manually correct the values via the
PATCH /confirm endpoint. The raw_cv is still populated.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from daymark_scan_engine import ScanResult, process_scan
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

    Steps (mirroring spec ``background-task-processing-a``):

    1. Open a fresh :class:`AsyncSession` (or use the injected one).
    2. Load the scan row; bail if status != 'pending'.
    3. Set status = 'processing', commit.
    4. Read image bytes from disk.
    5. Call ``scan_engine.process_scan`` (first pass — no roi_map yet,
       since we don't know the page).
    6. On QR failure: persist failed status + error, return.
    7. Resolve decoded pid → :class:`PageInstance` joined to
       :class:`Challenge` for cross-user check.
    8. On cross-user / unknown pid: persist failed status + error,
       return.
    9. Pin ``scan.page_instance_id``.
    10. Load roi_map from ``template_items.roi_config`` for the page's
        template. Filter to checkbox items (boolean-only per ADR-039).
    11. Re-run ``process_scan`` with ``expected_pid`` and ``roi_map``
        to perform classification.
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

    # Step 10: build the roi_map from the page's template_items.
    # Post-M7 polish (ADR-039 promoted): every active item is a
    # checkbox by definition, so the previous ``type == "checkbox"``
    # filter is gone with the column.
    items_stmt = select(TemplateItem).where(
        TemplateItem.template_id == page.template_id,
        TemplateItem.is_active.is_(True),
    )
    items = (await session.execute(items_stmt)).scalars().all()
    roi_map: dict[str, dict[str, float]] = {}
    for item in items:
        bbox = item.roi_config or {}
        # Skip items whose roi_config is empty / malformed — Phase 1
        # writes the bbox at render time, but pre-render rows or
        # corrupted blobs would otherwise crash the classifier.
        if not all(key in bbox for key in ("x", "y", "w", "h")):
            continue
        roi_map[str(item.id)] = {k: float(bbox[k]) for k in ("x", "y", "w", "h")}

    # Step 11: re-run with roi_map for actual classification.
    second_pass: ScanResult = process_scan(
        image_bytes,
        expected_pid=str(page.id),
        roi_map=roi_map,
    )

    # If the second pass surfaced a QR / alignment failure (would be
    # surprising — same image, same scan_engine), reuse the same error
    # vocabulary.
    if "qr_not_detected" in second_pass.errors or "unsupported_schema" in second_pass.errors:
        await _mark_failed(session, scan_id, "qr_not_detected")
        return
    if "alignment_failed" in second_pass.errors:
        await _mark_failed(session, scan_id, "cv_no_signal")
        return

    # Step 12: persist raw_cv + final status. needs_review when EVERY
    # classification came back ambiguous; otherwise completed. roi_bounds
    # errors on individual items are tolerated (they appear in the
    # errors list as `roi_bounds:<item_id>`) — the result is still
    # actionable for the items that DID classify.
    raw_cv = second_pass.raw_cv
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
