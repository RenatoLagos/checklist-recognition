"""Async SQLAlchemy 2 engine and session factory for the Daymark API.

This module is the **single source of truth** for database connectivity. It
constructs exactly one :class:`~sqlalchemy.ext.asyncio.AsyncEngine` per
process (driven by :func:`daymark_api.core.config.get_settings`) and exposes a
matching :func:`async_sessionmaker` and FastAPI dependency.

Design decisions (see ADR-005 in the change's design doc):

* Pool sizing is kept modest (``pool_size=5``) because Postgres connections
  are expensive and the single-user v1 has no concurrent-load requirements.
  ``pool_pre_ping=True`` detects stale connections after long idle periods
  (typical with autoscalers and load balancers) and ``pool_recycle=1800``
  (30 minutes) evicts connections before Postgres' default idle timeout
  closes them on us.
* ``expire_on_commit=False`` keeps ORM objects usable after the request
  transaction commits — FastAPI handlers frequently read attributes off a
  returned model **after** the outer ``async with`` block has committed,
  and the default ``True`` would trigger a lazy refresh that requires a
  live connection we no longer hold.
* ``get_session`` yields a session per request and always closes it, even on
  exceptions. Commit/rollback is the caller's responsibility — this is the
  FastAPI-idiomatic shape so handlers can decide their own transaction
  boundaries.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from daymark_api.core.config import get_settings

_settings = get_settings()

engine: AsyncEngine = create_async_engine(
    _settings.database_url,
    pool_size=5,
    pool_pre_ping=True,
    pool_recycle=1800,
    echo=False,
)
"""Process-wide async engine bound to ``settings.database_url``."""

AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)
"""Factory producing request-scoped :class:`AsyncSession` instances."""


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an :class:`AsyncSession` for the duration of a single request.

    Intended to be used as a FastAPI dependency::

        async def handler(session: AsyncSession = Depends(get_session)) -> ...

    The session is always closed on exit (success or exception). Callers are
    responsible for ``commit()``/``rollback()`` — this dependency does not
    open an implicit transaction.
    """

    async with AsyncSessionLocal() as session:
        yield session


__all__ = ["engine", "AsyncSessionLocal", "get_session"]
