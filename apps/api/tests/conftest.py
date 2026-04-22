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
    """

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c
