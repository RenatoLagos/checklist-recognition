"""FastAPI application entrypoint for Daymark.

All routes are mounted under the ``/api/v1`` prefix. Milestone 0 only exposes
the health endpoint used by Docker Compose healthchecks and CI smoke tests.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

API_V1_PREFIX = "/api/v1"

app = FastAPI(
    title="Daymark API",
    version="0.1.0",
    description="HTTP API for the Daymark printable habit tracker.",
)

v1_router = APIRouter(prefix=API_V1_PREFIX, tags=["v1"])


@v1_router.get("/health", summary="Liveness probe")
async def health() -> dict[str, str]:
    """Return a static OK payload.

    Used by the ``api`` container's Docker healthcheck and by CI smoke tests.
    Must remain dependency-free (no DB, no external calls) so it keeps passing
    even when downstream services are still booting.
    """

    return {"status": "ok"}


app.include_router(v1_router)
