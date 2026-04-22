"""ORM model for the ``audit_logs`` table.

An **audit log** is an append-only record of actions taken against the
system. It intentionally has no relationships back to other models:

* The table is high-volume and write-heavy; carrying ORM back-refs on
  User/Template/etc. would turn every lazy-load into a potential
  full-table scan.
* The ``entity_type`` + ``entity_id`` pair is a *soft* foreign key by
  design — audit rows must survive the deletion of their target
  (otherwise the audit itself is untrustworthy).

``user_id`` carries ``ON DELETE SET NULL`` rather than ``RESTRICT``
because we still want to keep the audit trail for a user who was later
removed; losing the user reference is acceptable (we can correlate
through ``entity_type='user'`` / ``entity_id``), losing the audit row is
not.

No ``TimestampMixin`` — audit logs are strictly append-only and
``updated_at`` would be a schema lie. Only ``CreatedAtMixin``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from daymark_api.core.base import Base, CreatedAtMixin, UUIDPrimaryKey

import uuid as _uuid


class AuditLog(Base, UUIDPrimaryKey, CreatedAtMixin):
    """An append-only audit record.

    Attributes:
        user_id: FK to :class:`User`, nullable, ``ON DELETE SET NULL``
            so the record survives user deletion.
        entity_type: Soft-FK discriminator (e.g. ``template``,
            ``page_instance``, ``scan``).
        entity_id: Soft-FK target ID. Plain UUID column — NOT a
            database-level FK, so it survives deletions of the target.
        action: Free-form verb (``create``, ``update``, ``delete``,
            ``upload_scan``, etc.).
        payload: JSONB blob with action-specific detail (before/after
            diffs, request context). Nullable — some actions log just
            the fact that they happened.
    """

    __tablename__ = "audit_logs"

    user_id: Mapped["_uuid.UUID | None"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped["_uuid.UUID"] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


__all__ = ["AuditLog"]
