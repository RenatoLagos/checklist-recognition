"""HTTP handlers for the ``api/scans`` domain (M7).

Three endpoints, all under ``/api/v1/scans``:

* ``POST /api/v1/scans`` — multipart image upload, returns 202 with
  ``{scan_id, processing_status}``.
* ``GET /api/v1/scans/{scan_id}`` — polling endpoint. Returns the
  current ``processing_status`` plus ``raw_cv`` once the BackgroundTask
  classifies the image.
* ``PATCH /api/v1/scans/{scan_id}/confirm`` — user confirms / overrides
  CV results and the router writes ``item_results`` rows tagged
  ``source='cv'``.

Shared invariants (mirroring M4-M6 conventions):

1. **User-scoping.** Every read/write goes through user-scoping. The
   GET / PATCH endpoints scope dual-mode:
   - Pre-resolution scans (``page_instance_id IS NULL``) are visible
     ONLY to the uploader, scoped by ``scans.uploaded_by_user_id ==
     current_user.id``.
   - Post-resolution scans (``page_instance_id IS NOT NULL``) are
     visible via the same JOIN every other table follows:
     ``scans → page_instances → challenges.user_id ==
     current_user.id``. The router prefers the JOIN path for its
     stronger guarantee (matches the `cross-user-guardrails-b` spec).
   - For PATCH /confirm the scan MUST already be resolved (status ∈
     ``{completed, needs_review}``) — pre-resolution rows can't have
     item_results written against them by definition.

2. **404 not 403.** Every cross-user denial returns 404 (consistent
   with M2-M6). 403 would leak existence.

3. **Path-traversal safety.** The router NEVER trusts the DB column
   for filesystem path construction. It always derives ``SCAN_ROOT /
   f"{scan_id}.jpg"`` server-side from the UUID — same pattern as M5
   (ADR-026 / spec ``path-traversal-safety``).

4. **Pillow normalization.** Every uploaded image is verify()-d for
   magic bytes, EXIF-rotated, resized so longest edge ≤ 2000px, and
   re-encoded as JPEG quality 90. The original is discarded (privacy:
   no EXIF GPS leakage; spec ``image-storage-lifecycle-b`` →
   ``Original Format Discarded``).

5. **BackgroundTasks orchestration.** The CV pipeline runs OUT-OF-BAND
   via FastAPI's ``BackgroundTasks``. The HTTP request session has
   already closed by the time the task runs; the task opens its own
   session via :data:`AsyncSessionLocal`. See
   :mod:`daymark_api.scan_processor` for the orchestrator.

6. **Limits + magic bytes.** Uploads larger than 15MB → 413, wrong
   magic bytes (non-JPEG/PNG/HEIC) → 415. Both checks happen BEFORE
   any DB write so a hostile payload never inflates the table.
"""

from __future__ import annotations

import logging
import os
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.auth import get_current_user
from daymark_api.core.db import get_session
from daymark_api.core.errors import NotFoundError
from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.scan import Scan
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User
from daymark_api.schemas.scans import (
    ScanConfirmRequest,
    ScanCreateResponse,
    ScanReadResponse,
)
from daymark_api.scan_processor import process_scan_task

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Module-level config
# ---------------------------------------------------------------------------

# Path where uploaded scans live on disk. Mirrors the ``DAYMARK_SCAN_ROOT``
# convention from :mod:`daymark_api.scan_processor` so the lifespan
# handler, the upload endpoint, and the BackgroundTask all agree on a
# single directory. Tests monkeypatch this constant to a per-test
# tmp_path; the default matches the compose volume mount.
SCAN_ROOT: Path = Path(os.environ.get("DAYMARK_SCAN_ROOT", "/app/data/scans"))

# 15 MB — same threshold as the spec ``api-scans-upload-a``. Larger
# uploads return 413. 15MB is plenty of headroom for a phone photo of
# a printed page (typical: 2-4MB after JPEG compression).
MAX_UPLOAD_BYTES: int = 15 * 1024 * 1024

# Pillow accepts dozens of formats; we only allow JPEG / PNG. HEIC
# requires the `pillow-heif` extension which isn't installed in M7;
# uploads of HEIC will fail at ``Image.open()`` and surface as 415.
# Spec ``api-scans-upload-a`` lists HEIC as future work — adding it
# means installing ``pillow-heif`` and registering its opener.
_ALLOWED_PIL_FORMATS: frozenset[str] = frozenset({"JPEG", "PNG"})

# Longest-edge cap after resize. Bigger than this and the file size
# explodes without adding CV signal — the QR + checkboxes are well
# within 2000px even on a high-DPI scan.
_RESIZE_MAX_EDGE: int = 2000


# Single router that owns ``/api/v1/scans``. Only one prefix here
# (unlike M5 pages which split between /challenges/{id}/pages and
# /pages/{id}); the spec doesn't nest scans under a parent resource.
scans_router = APIRouter(prefix="/scans", tags=["scans"])


# ---------------------------------------------------------------------------
# POST /api/v1/scans — multipart upload + 202
# ---------------------------------------------------------------------------


@scans_router.post(
    "",
    response_model=ScanCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a page photo for CV processing (async)",
)
async def create_scan(
    background_tasks: BackgroundTasks,
    image: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ScanCreateResponse:
    """Persist ``image`` to disk + insert a ``pending`` scans row + queue CV.

    Validation order (cheapest → most expensive):

    1. Read the bytes from the upload. Reject 413 if > 15MB.
    2. Pillow ``verify()`` to confirm magic bytes are JPEG/PNG. Reject
       415 otherwise. ``verify()`` consumes the BytesIO buffer, so we
       re-open the bytes for the actual processing pass.
    3. Convert to RGB, EXIF-rotate, resize to longest edge = 2000px,
       re-encode as JPEG quality 90.
    4. Insert the scans row with ``processing_status='pending'``,
       ``uploaded_by_user_id=current_user.id``, ``page_instance_id=
       NULL`` (the BackgroundTask resolves it after QR decode).
    5. Write the JPEG bytes to ``SCAN_ROOT/{scan_id}.jpg``.
    6. Queue ``process_scan_task(scan_id)`` via BackgroundTasks.
    7. Return 202 with the new scan_id.

    Failure handling:

    * Disk write failure AFTER row insert: the row is best-effort
      deleted so we don't leave a "pending" scan with no image
      (spec ``error-handling-b`` → 500 on disk full). The exception
      bubbles up so the shared error handler emits a 500.
    * BackgroundTask scheduling cannot fail synchronously (it just
      appends to a list), so the 202 is always reachable once the
      file is on disk + the row is committed.

    Args:
        background_tasks: Injected by FastAPI; receives the CV task.
        image: Multipart upload field. ``UploadFile`` because Starlette
            buffers larger bodies to disk to avoid OOMing on big
            uploads.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped :class:`AsyncSession`.

    Returns:
        202 :class:`ScanCreateResponse` echoing the new ``scan_id``
        and ``processing_status='pending'``.

    Raises:
        HTTPException: 413 on oversize payload; 415 on bad magic bytes.
    """

    # Step 1: read bytes, enforce size limit. ``UploadFile.read()``
    # streams the whole body into memory — for our 15MB cap this is
    # fine; for a multi-GB upload we'd stream chunked.
    raw = await image.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="payload_too_large",
        )

    # Step 2: magic byte validation via Pillow. ``verify()`` exhausts
    # the BytesIO buffer (it parses headers but doesn't decode the full
    # image), so we need a second BytesIO for the actual decode +
    # resize. Catching every Pillow error type that can fire during
    # format detection — verify() raises mostly UnidentifiedImageError /
    # SyntaxError, but old/corrupt files can also produce ValueError.
    try:
        with Image.open(BytesIO(raw)) as probe:
            probe.verify()
            detected_format = probe.format
    except (UnidentifiedImageError, SyntaxError, ValueError, OSError) as exc:
        logger.info("Rejecting upload: invalid image bytes (%s)", exc)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="unsupported_media_type",
        ) from exc

    if detected_format not in _ALLOWED_PIL_FORMATS:
        logger.info(
            "Rejecting upload: format=%s not in allowed=%s",
            detected_format,
            sorted(_ALLOWED_PIL_FORMATS),
        )
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="unsupported_media_type",
        )

    # Step 3: re-open + normalize. ``ImageOps.exif_transpose`` handles
    # phone-camera EXIF rotation hints; without it portraits come in
    # rotated 90° and the QR is in the wrong corner. Convert to RGB to
    # drop alpha (PNG) and prepare for JPEG encoding (which doesn't
    # support alpha).
    try:
        img = Image.open(BytesIO(raw))
        # Apply EXIF orientation BEFORE resize so width/height ratios
        # match what the user sees on their phone. PIL.ImageOps lives
        # in a submodule that needs an explicit import below.
        from PIL import ImageOps  # noqa: PLC0415 — lazy to keep cold-start cheap
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        # ``thumbnail`` resizes in place, preserving aspect ratio, with
        # longest-edge ≤ given size. Cheaper than computing the ratio
        # and calling ``resize`` ourselves.
        img.thumbnail((_RESIZE_MAX_EDGE, _RESIZE_MAX_EDGE))
        normalized = BytesIO()
        img.save(normalized, format="JPEG", quality=90, optimize=True)
        normalized_bytes = normalized.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        # If we got past step 2 verify() but still can't decode, it's
        # a partial / truncated image. Treat as 415 (consistent with
        # the magic-byte gate above).
        logger.warning("Pillow normalization failed after verify(): %s", exc)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="unsupported_media_type",
        ) from exc

    # Step 4: insert the scans row. ``page_instance_id`` is NULL until
    # the BackgroundTask resolves it. ``image_path`` is set to the
    # canonical path the upload will land at — the FE never reads this
    # field directly (it's a "has the file landed?" boolean-ish flag),
    # the GET endpoint serves the body via the server-derived path
    # (path-traversal safety).
    scan_id = uuid4()
    image_path = SCAN_ROOT / f"{scan_id}.jpg"
    scan = Scan(
        id=scan_id,
        page_instance_id=None,
        uploaded_by_user_id=current_user.id,
        image_path=str(image_path),
        processing_status="pending",
    )
    session.add(scan)

    # Commit BEFORE the disk write so a row exists for the BackgroundTask
    # to find. If the disk write fails after this, we explicitly delete
    # the row to maintain the invariant "every scans row has a file on
    # disk OR is in failed state". Disk write failure during upload is
    # rare enough (spec error-handling-b "500 on disk full") that we
    # don't need a more elaborate two-phase commit.
    try:
        await session.commit()
    except IntegrityError:
        # uuid4 collision is astronomically unlikely; if it happens
        # we just bubble — the shared 409 handler picks it up.
        await session.rollback()
        raise

    # Step 5: persist file to disk under the canonical path. mkdir is
    # idempotent (the lifespan handler already created the dir, but
    # belt-and-braces if a test or fresh container starts before the
    # lifespan runs).
    try:
        SCAN_ROOT.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(normalized_bytes)
    except OSError as exc:
        # Disk full / permission denied. Clean up the orphaned row so
        # we don't leave a "pending" scan that never gets a file.
        logger.exception("Failed to persist scan image to %s", image_path)
        try:
            await session.delete(scan)
            await session.commit()
        except Exception:  # noqa: BLE001 — best-effort cleanup
            logger.exception("Failed to delete orphaned scan row %s", scan_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="internal_error",
        ) from exc

    # Step 6: queue the CV task. BackgroundTasks runs AFTER the
    # response is shipped — this call is synchronous (it just appends
    # to a list), no actual scheduling work happens here.
    background_tasks.add_task(process_scan_task, scan_id)

    # Step 7: 202 with the scan_id.
    return ScanCreateResponse(
        scan_id=scan_id,
        processing_status="pending",
    )


# ---------------------------------------------------------------------------
# GET /api/v1/scans/{scan_id} — polling envelope
# ---------------------------------------------------------------------------


@scans_router.get(
    "/{scan_id}",
    response_model=ScanReadResponse,
    summary="Get the current processing state of a scan",
)
async def get_scan(
    scan_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ScanReadResponse:
    """Return the current ``ScanReadResponse`` envelope for ``scan_id``.

    Authorization is dual-mode (spec ``api-scans-status-b``):

    * Pre-resolution rows (``page_instance_id IS NULL``) are visible
      ONLY to the uploader.
    * Post-resolution rows are visible to the user who owns the
      resolved page (via the standard JOIN). For the single-user v1
      these are equivalent, but the routing logic shipping here is
      multi-user-ready.

    Cross-user / unknown id → 404 with ``{"detail": "not_found"}``.

    Args:
        scan_id: UUIDv7 from the path.
        current_user: Auth-resolved :class:`User`.
        session: Request-scoped session.

    Returns:
        :class:`ScanReadResponse` with status, raw_cv, error, etc.

    Raises:
        NotFoundError: 404 when the scan is not visible to the
            current user (cross-user OR unknown id).
    """

    scan = await _fetch_scan_or_404(session, current_user, scan_id)
    return _scan_to_response(scan)


# ---------------------------------------------------------------------------
# PATCH /api/v1/scans/{scan_id}/confirm — user-confirms CV results
# ---------------------------------------------------------------------------


@scans_router.patch(
    "/{scan_id}/confirm",
    response_model=ScanReadResponse,
    summary="Confirm CV results and write item_results",
)
async def confirm_scan(
    scan_id: UUID,
    payload: ScanConfirmRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ScanReadResponse:
    """Persist user-confirmed CV values into ``item_results`` UPSERT-style.

    Body shape (spec ``api-scans-confirm-a``):

    * ``values`` — list of ``{template_item_id, value_bool}`` entries.
    * ``delete_image_on_confirm`` — opt-in unlink of the file at
      ``image_path`` after the DB commit succeeds.

    For each entry the router writes / updates an :class:`ItemResult`
    row with:

    * ``page_instance_id`` from the resolved scan
    * ``template_item_id`` from the entry
    * ``value_bool`` from the entry
    * ``source='cv'`` (this row originated from CV, even if the user
      overrode the value)
    * ``scan_id`` so analytics can join back to the photo
    * ``confidence`` from ``raw_cv[item_id].confidence`` (or NULL if
      the item wasn't in raw_cv — data drift case)
    * ``corrected_manually`` = True iff the submitted value differs
      from the CV-decoded value (or the item wasn't in raw_cv)

    Failure modes:

    * Scan not resolved (``page_instance_id IS NULL``) OR not in
      ``{completed, needs_review}``: 422 ``scan_not_reviewable``.
    * Cross-user / unknown scan_id: 404.
    * template_item_id doesn't belong to the page's template: 404.

    Args:
        scan_id: UUIDv7 from the path.
        payload: Validated :class:`ScanConfirmRequest`.
        current_user: Auth-resolved user.
        session: Request-scoped session; committed on success.

    Returns:
        Refreshed :class:`ScanReadResponse` reflecting any state
        transitions.

    Raises:
        NotFoundError: 404 cross-user / unknown id.
        HTTPException: 422 when scan_not_reviewable.
    """

    scan = await _fetch_scan_or_404(session, current_user, scan_id)

    # Reviewable check: only resolved scans whose CV completed (or are
    # marked needs_review) can have item_results written. Pre-resolution
    # / failed / processing scans are not reviewable per spec
    # `api-scans-confirm-a`.
    if scan.processing_status not in {"completed", "needs_review"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="scan_not_reviewable",
        )

    # Defense-in-depth: a reviewable scan SHOULD have a resolved page,
    # but assert it explicitly so a future bug that flips the status
    # without resolving the page surfaces as 422 not 500.
    if scan.page_instance_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="scan_not_reviewable",
        )

    # Pre-load the page's template_id once so we can reject foreign
    # template_items in the loop without a per-item query.
    page = await session.get(PageInstance, scan.page_instance_id)
    if page is None:
        # Should be unreachable given FK RESTRICT; defensive 404.
        raise NotFoundError("not_found")

    raw_cv: dict[str, dict[str, object]] = scan.raw_cv or {}

    for entry in payload.values:
        # Validate the template_item_id belongs to the page's template.
        # Cross-template references are 404 (spec
        # `api-scans-confirm-a` reuses M4's "no template crossing"
        # rule).
        item_stmt = select(TemplateItem).where(
            TemplateItem.id == entry.template_item_id,
            TemplateItem.template_id == page.template_id,
        )
        template_item = (await session.execute(item_stmt)).scalar_one_or_none()
        if template_item is None:
            raise NotFoundError("not_found")

        # Look up CV-decoded value + confidence for this item. Items
        # absent from raw_cv (data drift between render-time roi_map
        # and CV-time classification) write NULL confidence + flip
        # corrected_manually=True (spec
        # `api-scans-confirm-b/Confirm value not in raw_cv`).
        cv_entry = raw_cv.get(str(entry.template_item_id))
        if cv_entry is None:
            cv_value_bool: bool | None = None
            cv_confidence: float | None = None
            corrected_manually = True
        else:
            cv_value = cv_entry.get("value")
            cv_value_bool = cv_value == "filled"
            raw_conf = cv_entry.get("confidence")
            cv_confidence = float(raw_conf) if raw_conf is not None else None
            corrected_manually = entry.value_bool != cv_value_bool

        # UPSERT keyed by (page_instance_id, template_item_id) — the
        # uq_item_results_page_item constraint enforces "one result per
        # (page, item)". Re-confirm overwrites in place.
        existing_stmt = select(ItemResult).where(
            ItemResult.page_instance_id == scan.page_instance_id,
            ItemResult.template_item_id == entry.template_item_id,
        )
        existing = (await session.execute(existing_stmt)).scalar_one_or_none()

        if existing is None:
            session.add(
                ItemResult(
                    page_instance_id=scan.page_instance_id,
                    template_item_id=entry.template_item_id,
                    value_bool=entry.value_bool,
                    source="cv",
                    scan_id=scan.id,
                    confidence=cv_confidence,
                    corrected_manually=corrected_manually,
                ),
            )
        else:
            existing.value_bool = entry.value_bool
            existing.source = "cv"
            existing.scan_id = scan.id
            existing.confidence = cv_confidence
            existing.corrected_manually = corrected_manually

    await session.commit()

    # Optional file unlink — happens AFTER the DB commit so a partial
    # state (file gone, DB unwritten) is impossible. Unlink failures
    # are best-effort logged (spec
    # `image-storage-lifecycle-a/Idempotent unlink`).
    if payload.delete_image_on_confirm:
        derived_path = SCAN_ROOT / f"{scan.id}.jpg"
        try:
            derived_path.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "Failed to unlink scan image scan_id=%s path=%s",
                scan.id,
                derived_path,
                exc_info=True,
            )

    # Refresh + return the current scan envelope. processing_status
    # is unchanged (the scan stays at completed/needs_review post-
    # confirm); the FE re-renders to show the saved state.
    await session.refresh(scan)
    return _scan_to_response(scan)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _fetch_scan_or_404(
    session: AsyncSession,
    user: User,
    scan_id: UUID,
) -> Scan:
    """Return the scan ``user`` is authorized to see, or raise 404.

    Authorization is dual-mode (see module docstring + spec
    ``api-scans-status-b``):

    * Pre-resolution row (``page_instance_id IS NULL``): visible only
      to ``scan.uploaded_by_user_id == user.id``.
    * Post-resolution row: visible via the JOIN
      ``scans → page_instances → challenges.user_id``.

    Both branches are baked into a single SQL statement using OR so
    we do one round-trip. Cross-user / unknown id → :class:`NotFoundError`.
    """

    # Single statement: match by id AND (uploader is user, OR the
    # resolved page's challenge belongs to user). The LEFT JOIN means
    # pre-resolution rows pass the second branch with NULL on the join
    # side — which fails the WHERE on Challenge.user_id, so the OR's
    # first branch (uploaded_by_user_id) is what carries them.
    stmt = (
        select(Scan)
        .outerjoin(PageInstance, PageInstance.id == Scan.page_instance_id)
        .outerjoin(Challenge, Challenge.id == PageInstance.challenge_id)
        .where(
            Scan.id == scan_id,
            (Scan.uploaded_by_user_id == user.id) | (Challenge.user_id == user.id),
        )
    )
    result = await session.execute(stmt)
    scan = result.scalars().first()
    if scan is None:
        raise NotFoundError("not_found")
    return scan


def _scan_to_response(scan: Scan) -> ScanReadResponse:
    """Map a :class:`Scan` ORM row to :class:`ScanReadResponse`.

    Single source of truth for the wire shape so GET and PATCH both
    serialize identically. ``raw_cv`` and ``error`` are exposed
    verbatim from the DB columns; the schema's nullability handles
    the pre-resolution / pending cases.
    """

    return ScanReadResponse(
        scan_id=scan.id,
        processing_status=scan.processing_status,
        raw_cv=scan.raw_cv,
        error=scan.error,
        page_instance_id=scan.page_instance_id,
        created_at=scan.created_at,
        processed_at=scan.processed_at,
    )


__all__ = ["MAX_UPLOAD_BYTES", "SCAN_ROOT", "scans_router"]
