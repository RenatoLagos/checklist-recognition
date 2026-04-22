"""ORM model for the ``challenges`` table.

A **challenge** is a time-bounded habit streak (e.g. "30 days of water").
Challenges are append-only with a status field that walks through
``active`` → (``completed`` | ``abandoned``). The end-state is terminal —
there's no resume from ``abandoned``, a new challenge is created instead —
so ``updated_at`` doesn't add value and the table uses ``CreatedAtMixin``
alone (append-only contract).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    import uuid

    from daymark_api.models.page_instance import PageInstance
    from daymark_api.models.user import User


class Challenge(Base, UUIDPrimaryKey, CreatedAtMixin):
    """A time-bounded habit challenge.

    Attributes:
        user_id: FK to :class:`User`. ``ON DELETE RESTRICT`` — archive or
            reassign the challenges before deleting a user.
        name: Short label (e.g. "Agua 30 días").
        description: Optional detail shown in the dashboard.
        total_days: Target length of the challenge. Plain integer
            because the UI renders "Day N of total_days".
        start_date: Day-of-year the challenge begins. Date (not
            timestamp) because challenges are counted by day, not by
            wall-clock instant.
        end_date: Day the challenge ends. Nullable because an active
            challenge may not have been completed yet — only set once
            the status moves to ``completed`` or ``abandoned``.
        status: One of ``active`` / ``completed`` / ``abandoned``.
            Enforced by a named CHECK (``ck_challenges_status``).
    """

    __tablename__ = "challenges"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'completed', 'abandoned')",
            name="ck_challenges_status",
        ),
    )

    user_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    total_days: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default="active",
    )

    user: Mapped["User"] = relationship("User", back_populates="challenges")
    page_instances: Mapped[list["PageInstance"]] = relationship(
        "PageInstance",
        back_populates="challenge",
    )


__all__ = ["Challenge"]
