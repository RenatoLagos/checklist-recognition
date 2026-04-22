"""Declarative base and cross-cutting column mixins for the ORM.

Every ORM model in :mod:`daymark_api.models` inherits from :class:`Base`.
The metadata object attached to the base carries a **naming convention** so
that every index, unique, check, foreign-key, and primary-key constraint
Alembic autogenerates is stable across machines and reviews — migrations
diff on the constraint *name*, not the column set, so ad-hoc auto-generated
names would produce constant churn.

Three mixins capture the column patterns the blueprint (§4) imposes on
every table:

* :class:`UUIDPrimaryKey` — UUIDv7 primary keys generated **on the Python
  side** (``uuid_utils.uuid7``) so callers can echo the ID back to the
  client without an extra ``RETURNING`` round-trip. UUIDv7 is chosen over
  v4 because its leading timestamp bits keep the B-tree index ordered by
  insertion time, avoiding the hot-spot writes that plague v4 PKs.

* :class:`TimestampMixin` — ``created_at`` *and* ``updated_at``. ``updated_at``
  is kept in sync by the Postgres trigger ``touch_updated_at`` installed in
  the initial migration (ADR-005): the ORM doesn't own time, the DB does.
  Python still writes an initial value on INSERT so newly created rows
  always have ``updated_at == created_at`` even before the trigger fires.

* :class:`CreatedAtMixin` — the append-only variant for tables that should
  never mutate after insert (``audit_logs``, ``challenges``, ``scans``,
  ``page_instances``, ``item_results``). Intentionally no ``updated_at``
  so the schema actively *prevents* mutation bookkeeping on rows that are
  supposed to be immutable.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import uuid_utils
from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Alembic compares constraint names when diffing; unstable auto-generated
# names would mean every `alembic revision --autogenerate` produced spurious
# "rename" migrations. This convention is copied verbatim from SQLAlchemy's
# official recipe and aligns with the names used in the initial migration.
_NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _uuid7() -> uuid.UUID:
    """Return a UUIDv7 as a stdlib :class:`uuid.UUID`.

    ``uuid_utils.uuid7()`` returns a ``uuid_utils.UUID`` which is a
    drop-in equivalent but NOT the same type as the stdlib's
    :class:`uuid.UUID`. :class:`~sqlalchemy.dialects.postgresql.UUID` with
    ``as_uuid=True`` expects the stdlib type on the way in (it calls
    ``uuid.UUID(...)`` on anything else), so we wrap once here to keep
    mypy happy and avoid the hidden conversion at bind time.
    """

    return uuid.UUID(str(uuid_utils.uuid7()))


class Base(DeclarativeBase):
    """SQLAlchemy 2 declarative base for all Daymark ORM models.

    The attached :class:`~sqlalchemy.MetaData` carries the project-wide
    naming convention (see :data:`_NAMING_CONVENTION`). Import this class
    — never call :func:`declarative_base` — so every model registers into
    the same metadata and Alembic's ``target_metadata`` picks them all up.
    """

    metadata = MetaData(naming_convention=_NAMING_CONVENTION)


class UUIDPrimaryKey:
    """Mixin: UUIDv7 primary key generated on the Python side.

    ``default=_uuid7`` passes the **callable**, not its result — SQLAlchemy
    re-invokes it per row so every insert gets a fresh ID. Writing
    ``default=_uuid7()`` would freeze a single ID at import time and every
    row would collide.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        primary_key=True,
        default=_uuid7,
    )


class TimestampMixin:
    """Mixin: ``created_at`` + ``updated_at``, both server-defaulted.

    The Postgres trigger ``touch_updated_at`` (installed by migration
    0001) keeps ``updated_at`` fresh on every UPDATE. Python also writes
    an initial value on INSERT so a freshly created row does not have a
    NULL ``updated_at`` window before the trigger fires (the trigger is
    BEFORE UPDATE, not BEFORE INSERT — this is deliberate, see ADR-005).
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class CreatedAtMixin:
    """Mixin: ``created_at`` only, for append-only tables.

    Applied to ``audit_logs``, ``challenges``, ``scans``, ``page_instances``,
    ``item_results``. These rows either never mutate (``audit_logs``) or
    have their own domain-specific lifecycle columns (``status``,
    ``processing_status``) that carry more meaning than a generic
    ``updated_at`` timestamp ever could.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


__all__ = ["Base", "UUIDPrimaryKey", "TimestampMixin", "CreatedAtMixin"]
