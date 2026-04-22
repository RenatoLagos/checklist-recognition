"""End-to-end tests for the startup seed and the ``GET /api/v1/me`` handler.

These tests exercise the complete boot path the production container
follows:

1. ``LifespanManager`` (via the ``client`` fixture) fires the FastAPI
   startup hook defined in :mod:`daymark_api.main`.
2. The hook opens a session and calls
   :func:`daymark_api.core.seed.ensure_default_user`, which inserts the
   single-user row against the disposable test DB.
3. A follow-up ``GET /api/v1/me`` hits the same savepoint-wrapped session
   and returns the seeded row serialized as :class:`~daymark_api.main.MeResponse`.

We explicitly check:

* Exactly one user row exists after startup (the seed did not double-insert).
* The response matches the wire contract (status 200, shape of
  ``MeResponse``, ``email == settings.daymark_user_email``,
  ``display_name`` defaults to the local part).
* A second in-process call to ``ensure_default_user`` is a no-op — it
  returns the same row the seed created and leaves the count at 1.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.config import get_settings
from daymark_api.core.seed import ensure_default_user
from daymark_api.models.user import User


@pytest.mark.asyncio
async def test_lifespan_seeds_exactly_one_user(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Startup seed populated the ``users`` table with exactly one row."""

    count = await db_session.scalar(select(func.count()).select_from(User))
    assert count == 1, f"Expected exactly one seeded user, found {count}"

    settings = get_settings()
    seeded = await db_session.scalar(
        select(User).where(User.email == settings.daymark_user_email),
    )
    assert seeded is not None
    assert seeded.email == settings.daymark_user_email
    assert seeded.display_name == settings.daymark_user_email.split("@", 1)[0]


@pytest.mark.asyncio
async def test_get_me_returns_seeded_user(client: AsyncClient) -> None:
    """``GET /api/v1/me`` returns the seeded user with the pinned shape."""

    response = await client.get("/api/v1/me")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload.keys()) == {"id", "email", "display_name", "created_at"}

    settings = get_settings()
    assert payload["email"] == settings.daymark_user_email
    assert payload["display_name"] == settings.daymark_user_email.split("@", 1)[0]
    # UUID and ISO-8601 timestamp shapes — we don't pin exact values.
    assert isinstance(payload["id"], str) and len(payload["id"]) == 36
    assert isinstance(payload["created_at"], str)


@pytest.mark.asyncio
async def test_ensure_default_user_is_idempotent_in_process(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Calling the seed a second time in the same process is a no-op.

    After the startup hook already seeded once, a direct call to
    :func:`ensure_default_user` must return the existing row (same ``id``)
    and MUST NOT insert a duplicate — the count stays at 1.
    """

    settings = get_settings()
    first = await db_session.scalar(
        select(User).where(User.email == settings.daymark_user_email),
    )
    assert first is not None

    again = await ensure_default_user(db_session, settings.daymark_user_email)

    assert again.id == first.id
    count = await db_session.scalar(select(func.count()).select_from(User))
    assert count == 1, f"Second seed call must not insert; count was {count}"
