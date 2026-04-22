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

from sqlalchemy import String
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
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)

    templates: Mapped[list["Template"]] = relationship(
        "Template",
        back_populates="user",
    )
    challenges: Mapped[list["Challenge"]] = relationship(
        "Challenge",
        back_populates="user",
    )


__all__ = ["User"]
