"""FastAPI application entrypoint for Daymark.

All routes are mounted under the ``/api/v1`` prefix.

Boot lifecycle (ADR-006 in the change's design doc):

* **Startup** — a FastAPI ``lifespan`` runs the single-user seed
  (:func:`daymark_api.core.seed.ensure_default_user`) inside its own
  :class:`AsyncSession`. The seed is idempotent, so every worker in a
  multi-worker deploy can safely execute it; race losers fall into the
  ``IntegrityError`` branch inside the seed module.

* **Shutdown** — the shared :data:`~daymark_api.core.db.engine` is
  disposed via :meth:`AsyncEngine.dispose`, which waits for in-flight
  connections to return to the pool and then closes them cleanly. If we
  skipped this, Postgres would log "connection reset by peer" on every
  graceful shutdown and CI containers would occasionally hang on SIGTERM.

Routes exposed in Milestone 1:

* ``GET /api/v1/health`` — dependency-free liveness probe. Still
  consumed by the Docker Compose healthcheck and CI smoke tests, so
  its shape must not change.
* ``GET /api/v1/me`` — returns the single seeded user. Proves the
  settings + engine + session + seed + ORM stack is wired correctly
  end-to-end (the first handler that actually touches the DB).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.config import get_settings
from daymark_api.core.db import AsyncSessionLocal, engine, get_session
from daymark_api.core.errors import register_error_handlers
from daymark_api.core.seed import ensure_default_user
from daymark_api.models.user import User
from daymark_api.routers.challenges import router as challenges_router
from daymark_api.routers.landing import router as landing_router
from daymark_api.routers.pages import (
    PDF_ROOT,
    challenges_pages_router,
    pages_router,
)
from daymark_api.routers.scans import SCAN_ROOT, scans_router
from daymark_api.routers.templates import router as templates_router

logger = logging.getLogger(__name__)

API_V1_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Seed the default user on startup; dispose the engine on shutdown.

    The seed runs once per worker on cold boot (idempotent, race-safe —
    see :mod:`daymark_api.core.seed`). We intentionally open a **fresh
    one-shot session** here instead of reusing the request-scoped
    :func:`get_session` generator: the lifespan has no "request"
    semantics and running the seed through a dependency-style generator
    would over-complicate startup for zero benefit.

    The engine is disposed on shutdown so ``docker compose down`` and
    uvicorn's graceful SIGTERM path both close Postgres connections
    cleanly, avoiding noisy server-side log lines.
    """

    settings = get_settings()

    # M5: make sure the PDF storage directory exists before any render
    # request can hit the router. The pdf_engine's
    # ``render_page_to_path`` also mkdirs lazily (belt-and-suspenders),
    # but creating it here once at boot avoids racing multiple workers
    # on a cold compose volume mount.
    try:
        PDF_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # A misconfigured host bind-mount that rejects mkdir is an
        # infrastructure problem, not a boot-blocking one for the rest
        # of the API — log a warning and let the render endpoint be
        # the one that surfaces the 500 if a request actually arrives.
        logger.warning(
            "Failed to ensure PDF_ROOT=%s exists: %s", PDF_ROOT, exc,
        )

    # M7 Phase 3: same belt-and-braces idempotent mkdir for the scans
    # storage dir. The upload endpoint also calls ``mkdir`` lazily, but
    # creating it once at boot avoids the rare race where the first
    # multipart POST hits a fresh container.
    try:
        SCAN_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(
            "Failed to ensure SCAN_ROOT=%s exists: %s", SCAN_ROOT, exc,
        )

    async with AsyncSessionLocal() as session:
        try:
            await ensure_default_user(session, settings.daymark_user_email)
        except ProgrammingError as exc:
            # First boot before `alembic upgrade head` has run: the `users`
            # table does not exist yet. Do NOT crash the container — the
            # operator needs it healthy to exec `make db-migrate`. Once
            # migrations land and the api restarts, this seed will run
            # cleanly on the second boot.
            await session.rollback()
            logger.warning(
                "Seed skipped: schema not ready (%s). Run `make db-migrate`, "
                "then restart the api container so the seed can complete.",
                exc.orig if hasattr(exc, "orig") else exc,
            )

    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(
    title="Daymark API",
    version="0.1.0",
    description="HTTP API for the Daymark printable habit tracker.",
    lifespan=lifespan,
)

# Wire shared exception handlers (DomainError subclasses, IntegrityError,
# NoResultFound) so every router that ships after this line inherits the
# uniform ``{"detail": "..."}`` error shape without per-route boilerplate.
register_error_handlers(app)

v1_router = APIRouter(prefix=API_V1_PREFIX, tags=["v1"])


class MeResponse(BaseModel):
    """Wire shape of ``GET /api/v1/me``.

    Explicit Pydantic model (instead of returning the ORM instance
    directly) so the serialization contract is pinned: if somebody adds
    a column to :class:`User` later, it does not silently leak onto the
    wire — the response is whatever this schema says it is.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    display_name: str
    created_at: datetime


@v1_router.get("/health", summary="Liveness probe")
async def health() -> dict[str, str]:
    """Return a static OK payload.

    Used by the ``api`` container's Docker healthcheck and by CI smoke tests.
    Must remain dependency-free (no DB, no external calls) so it keeps passing
    even when downstream services are still booting.
    """

    return {"status": "ok"}


@v1_router.get(
    "/me",
    response_model=MeResponse,
    summary="Return the currently-configured single user",
)
async def get_me(session: AsyncSession = Depends(get_session)) -> MeResponse:
    """Return the user whose email matches ``settings.daymark_user_email``.

    The row is guaranteed to exist by the startup seed (see
    :func:`lifespan`). If the handler cannot find it, the seed either
    did not run (lifespan misconfigured, tests bypassing startup, etc.)
    or the row was manually deleted — both are **infrastructure bugs**,
    not "user not found" errors. We surface 503 Service Unavailable
    with a diagnostic message so operators can distinguish this case
    from a genuine 404 on other endpoints later.
    """

    settings = get_settings()
    result = await session.execute(
        select(User).where(User.email == settings.daymark_user_email).limit(1),
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Default user row is missing. The startup seed did not run or "
                "the row was deleted out-of-band. Check the lifespan logs and "
                "re-deploy."
            ),
        )
    return MeResponse.model_validate(user)


# Mount domain routers under the shared ``/api/v1`` prefix. Each router
# owns its own URL prefix (e.g. ``/templates``) and tag metadata, so
# adding a new domain is a two-line change: one import above, one
# ``include_router`` call here.
v1_router.include_router(templates_router)
v1_router.include_router(challenges_router)
# M4 — pages domain. Two routers because the URL layout is split:
# ``challenges_pages_router`` owns ``/challenges/{id}/pages`` (nested
# under a challenge); ``pages_router`` owns ``/pages/{id}`` (detail and
# nested item-result upsert). Both share the ``pages`` tag so Swagger
# groups them together.
v1_router.include_router(challenges_pages_router)
v1_router.include_router(pages_router)
# M7 — scans domain. Single router (not split like pages) because the
# scan resource has no parent in the URL hierarchy: uploads carry their
# own QR identification and the FE polls /scans/{id} directly.
v1_router.include_router(scans_router)
# M10 — landing domain. Single GET-only endpoint that aggregates the
# user's profile + global stats + per-challenge cards + calendar
# heatmap into one response. The aggregation service eager-loads the
# full Challenge → PageInstance → (Scan, ItemResult, Template → Items)
# tree in a single bounded JOIN per request — see
# ``daymark_api.services.landing.build_landing_response``.
v1_router.include_router(landing_router)

app.include_router(v1_router)
