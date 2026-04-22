"""Idempotent single-user seed for the Daymark API.

Daymark v1 is explicitly single-user: exactly one row must exist in the
``users`` table at runtime, matching ``settings.daymark_user_email``. This
module is the **only** place the seed is applied. It runs once per process
from the FastAPI ``lifespan`` startup hook (see :mod:`daymark_api.main`).

Idempotency contract (design ADR-006):

* If a user with the configured email already exists, the seed is a no-op
  and the existing row is returned **unchanged** — never reassigning
  ``display_name`` or any other field. The blueprint deliberately allows
  hand-edits to user rows in the DB without the seed clobbering them on
  the next boot.

* If the row does not exist, it is inserted with ``display_name`` falling
  back to the email's local part when the caller did not supply one.

Race safety (multi-worker boot):

Uvicorn with ``--workers 4`` forks *after* import but *before* lifespan,
so every worker races to seed on cold start. The naive "SELECT → if
missing, INSERT" has a classic TOCTOU window where two workers both see
"missing", both INSERT, and one hits
:class:`~sqlalchemy.exc.IntegrityError` on the ``uq_users_email`` unique
constraint. We catch that specific error, roll back the failed
transaction, and re-SELECT — the other worker has committed by then, so
the second lookup always succeeds.

We deliberately stay ORM-native (no ``INSERT ... ON CONFLICT DO NOTHING
RETURNING``). A raw SQL upsert would return rows disconnected from the
session's identity map, and callers would receive a dict-like mapping
instead of a :class:`User` instance with relationships wired up. That
difference bleeds into every handler that treats the seeded user like a
normal ORM object (``user.templates``, ``user.challenges``, etc.), so
the two milliseconds a retry might cost on a cold-boot collision are
well worth the type consistency.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.user import User


async def ensure_default_user(
    session: AsyncSession,
    email: str,
    display_name: str | None = None,
) -> User:
    """Return the :class:`User` for ``email``, creating it on first boot.

    The function is safe to call from every worker on every process start:

    * If the row exists, it is returned verbatim (no UPDATE).
    * If it does not exist, it is inserted with
      ``display_name = display_name or email.split("@")[0]``.
    * If two workers race and both try to INSERT, the loser catches
      :class:`~sqlalchemy.exc.IntegrityError` on the ``uq_users_email``
      constraint, rolls back, re-SELECTs, and returns the winner's row.

    Parameters:
        session: An open :class:`AsyncSession` bound to the production
            engine. The caller owns the session lifecycle; this function
            will ``commit()`` but will **not** close the session.
        email: The canonical login / seed-match key. In production this
            comes from ``settings.daymark_user_email``; tests may pass
            any valid email.
        display_name: Human-friendly name stamped on rendered pages.
            When ``None`` (the typical boot path), the email's local
            part (everything before ``@``) is used as a safe fallback
            so the column never goes empty — the schema marks it
            ``NOT NULL``.

    Returns:
        The persisted :class:`User` instance, fully loaded and attached
        to ``session`` so the caller can read ``user.id``,
        ``user.created_at``, and the relationship collections without
        triggering a lazy refresh.
    """

    # 1) Fast path: user already seeded on a previous boot.
    existing = await _fetch_user_by_email(session, email)
    if existing is not None:
        return existing

    # 2) Cold-boot path: attempt to INSERT, tolerating a racing worker
    #    that might have beaten us to the same unique email.
    user = User(
        email=email,
        display_name=display_name or email.split("@", 1)[0],
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        # Another worker committed the same email first. Discard our
        # pending state and refetch — the competing row is now visible
        # because its transaction has already committed.
        await session.rollback()
        winner = await _fetch_user_by_email(session, email)
        if winner is None:
            # Genuinely unexpected: the unique violation fired without a
            # committed row to show for it. Re-raise the original error
            # path would lose context, so raise a descriptive one.
            raise RuntimeError(
                "Seed integrity error: uq_users_email violated but no "
                f"row found for email={email!r}. This indicates a "
                "constraint on a different column or a DB inconsistency.",
            )
        return winner

    # 3) Refresh so ``created_at`` (server-default) and any trigger-side
    #    state is populated on the in-memory instance. Without this the
    #    caller would see None / unloaded attributes after commit on an
    #    ``expire_on_commit=False`` session.
    await session.refresh(user)
    return user


async def _fetch_user_by_email(session: AsyncSession, email: str) -> User | None:
    """Return the :class:`User` with ``email`` or ``None``.

    Factored out so both the fast-path read and the post-conflict
    re-SELECT share the exact same query shape — if the lookup strategy
    ever changes (indexed function call, case-insensitive match, etc.)
    both code paths move together.
    """

    result = await session.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


__all__ = ["ensure_default_user"]
