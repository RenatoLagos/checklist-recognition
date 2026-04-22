"""Single-user stub authentication for the Daymark v1 API.

v1 is explicitly single-user (blueprint §9). There is no login, no JWT, no
session cookie — the "current user" is whatever row matches
``settings.daymark_user_email`` in the ``users`` table, which is guaranteed
to exist by the startup seed (see :mod:`daymark_api.core.seed`).

This module is the **only** place the current user is resolved. Every
router MUST import :func:`get_current_user` by name and declare it as a
FastAPI dependency; no handler reads a client-provided ``user_id`` from
the request body, query string, or headers. Centralizing identity here
means the future multi-user migration is a single-file edit — swap this
module for real auth and every downstream router inherits the new
contract without churn.

Contract:

* If the seeded row exists, return the attached :class:`User` ORM
  instance. Callers can then feed it into :func:`user_scoped_select` in
  :mod:`daymark_api.core.repo` to build user-scoped queries.
* If the seeded row is missing, raise
  :class:`~fastapi.HTTPException` with status 503 and the same diagnostic
  shape ``GET /api/v1/me`` uses. This is an **infrastructure bug**, not a
  "user not found" 404 — the seed either did not run or was deleted
  out-of-band, and operators need to distinguish it from domain 404s on
  other resources.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.config import get_settings
from daymark_api.core.db import get_session
from daymark_api.models.user import User


async def get_current_user(
    session: AsyncSession = Depends(get_session),
) -> User:
    """Return the stub single user for the current request.

    Looks up the row whose ``email`` matches ``settings.daymark_user_email``.
    The row is guaranteed to exist by the FastAPI ``lifespan`` seed (see
    :mod:`daymark_api.main` and :mod:`daymark_api.core.seed`); a missing
    row is always an infrastructure issue, never a domain condition.

    Parameters:
        session: Request-scoped :class:`AsyncSession` from
            :func:`daymark_api.core.db.get_session`.

    Returns:
        The :class:`User` ORM instance attached to ``session``.

    Raises:
        HTTPException: 503 Service Unavailable when the seeded row is
            absent. The ``detail`` intentionally mirrors the diagnostic
            used by ``GET /api/v1/me`` so operators reading logs and
            response bodies observe a consistent error shape across the
            two endpoints that touch the single user.
    """

    settings = get_settings()
    result = await session.execute(
        select(User).where(User.email == settings.daymark_user_email).limit(1),
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Default user missing — seed did not run",
        )
    return user


__all__ = ["get_current_user"]
