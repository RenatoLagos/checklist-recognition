"""Shared pytest fixtures for the Daymark API test suite."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from daymark_api.main import app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Yield an ``httpx.AsyncClient`` wired to the FastAPI app via ASGI transport.

    Using ASGITransport avoids spinning up a real HTTP server — requests go
    straight into the app in-process, which keeps tests fast and deterministic.

    Lifespan note (important since we added the startup seed in Phase 3):

    ``httpx.ASGITransport`` dispatches only the ``http`` ASGI scope. It does
    NOT invoke the ``lifespan`` scope, so the FastAPI startup hook defined
    in :mod:`daymark_api.main` (which calls
    :func:`daymark_api.core.seed.ensure_default_user` and therefore needs a
    live Postgres) is skipped here. That's why unit tests like
    :mod:`test_health` — which intentionally do **not** stand up a database
    — keep working after lifespan was introduced. Integration tests that
    want the real startup path wrap the app with ``LifespanManager`` from
    ``asgi-lifespan`` (Phase 4) against a disposable migrated DB.
    """

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c
