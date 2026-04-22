"""Tests for the ``GET /api/v1/health`` endpoint."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_returns_200_and_ok_payload(client: AsyncClient) -> None:
    """Contract test: the health endpoint returns HTTP 200 and ``{"status":"ok"}``.

    This shape is relied on by the Docker Compose healthcheck for the ``api``
    service, so any change here is a breaking change for the deploy pipeline.
    """

    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_health_is_not_exposed_at_root(client: AsyncClient) -> None:
    """Regression guard: health MUST live under the ``/api/v1`` prefix.

    If this ever returns 200, someone removed the version prefix and every
    client that pins to ``/api/v1/health`` will start failing silently.
    """

    response = await client.get("/health")

    assert response.status_code == 404
