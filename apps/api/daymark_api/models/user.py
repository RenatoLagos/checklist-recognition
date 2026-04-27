"""ORM model for the ``users`` table.

v1 is explicitly single-user (one row, seeded on boot from
``DAYMARK_USER_EMAIL``) — but the schema is multi-user-ready from day one:
every other table carries a ``user_id`` FK so a later change only needs to
drop the "single row" invariant, not touch the schema. Append-only
(``CreatedAtMixin``): we never UPDATE a user row; identity changes produce a
new row (and, if we ever add auth, a separate profile table).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    from daymark_api.models.challenge import Challenge
    from daymark_api.models.template import Template


class User(Base, UUIDPrimaryKey, CreatedAtMixin):
    """A Daymark user.

    Attributes:
        email: Unique login / seed-matching key. Validated upstream by
            pydantic (:class:`pydantic.EmailStr` in ``Settings``); at the
            DB level the uniqueness constraint is the authority.
        display_name: Human-friendly name for rendered headers on printed
            pages. Non-null because every template header needs *some*
            name; callers must fall back to the email's local part before
            inserting if they have nothing better.
        avatar_url: Optional URL or local path to a profile image used
            on the landing page header (M10 / migration 0008). Nullable
            because v1 ships without an edit endpoint — the UI falls
            back to a placeholder when this column is NULL. Capped at
            1024 chars to match the DB column.
        bio: Optional free-form short description shown on the landing
            page header (M10 / migration 0008). ``Text`` (unbounded) at
            the DB level — the wire schema decides the rendered cap if
            an edit endpoint ships later.
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # M10 / migration 0008: profile-display fields surfaced by the new
    # ``GET /api/v1/landing`` endpoint. Both nullable, no default — the
    # existing single-user stub row continues to satisfy the schema
    # with NULLs in both new columns until a future edit endpoint ships.
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text(), nullable=True)

    templates: Mapped[list["Template"]] = relationship(
        "Template",
        back_populates="user",
    )
    challenges: Mapped[list["Challenge"]] = relationship(
        "Challenge",
        back_populates="user",
    )


__all__ = ["User"]
