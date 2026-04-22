"""Pydantic schemas for the ``api/challenges`` domain.

This module pins the wire shape of every request and response the
``/api/v1/challenges`` router emits. Three classes live here:

* :class:`ChallengeCreate` — strict request body for ``POST``. Inherits
  :class:`~daymark_api.schemas.common.StrictModel` so undeclared fields
  produce a 422; server-controlled columns (``id``, ``user_id``,
  ``created_at``) are intentionally absent so a client cannot forge them
  in. Also carries a ``model_validator`` that enforces
  ``start_date <= end_date`` when both are present.

* :class:`ChallengeUpdate` — strict request body for ``PATCH``. Every
  field is :class:`~typing.Optional`; handlers MUST use
  ``model_dump(exclude_unset=True)`` so unset keys are ignored and only
  the caller's declared fields are applied. Same ``start_date <=
  end_date`` guard as create, but the status FSM transition is
  **intentionally not enforced here** — we need the row's current status
  (read from the DB) to decide whether the target transition is legal,
  and that comparison lives in the router.

* :class:`ChallengeRead` — permissive response body. Inherits
  :class:`~daymark_api.schemas.common.ReadModel` (``from_attributes=True``)
  so the handler can pass the ORM instance directly into
  ``ChallengeRead.model_validate(challenge)``. ``user_id`` is
  intentionally **not** on the wire — v1 is single-user and the field is
  implied by auth context; exposing it would leak schema detail the UI
  does not need.

Design notes:

* ``total_days`` is a strictly positive integer (``gt=0``) — a challenge
  with zero days makes no sense and a negative value is nonsense. We
  reject at the wire boundary rather than deferring to the DB.
* ``status`` defaults to ``"active"`` on create, matching the ORM
  default; explicit values are allowed on create but the router will
  accept ``"completed"`` / ``"abandoned"`` only if the caller really
  meant to insert an already-terminal challenge (e.g. backfill). The
  FSM enforcement kicks in on ``PATCH``, not on ``POST``.
* ``end_date`` is always optional — an in-flight challenge has no end
  date yet. The ``start_date <= end_date`` guard only fires when both
  values are present in the payload.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import Field, model_validator

from daymark_api.schemas.common import (
    ChallengeStatus,
    ReadModel,
    StrictModel,
)


class ChallengeCreate(StrictModel):
    """Request body for ``POST /api/v1/challenges``.

    Server-controlled fields (``id``, ``user_id``, ``created_at``) are
    intentionally absent from this schema. ``StrictModel`` turns any
    undeclared key in the payload into a 422 — that includes those
    server-controlled names — so a client attempting to forge
    ``user_id`` in the body gets a clean validation error rather than
    silently shadowing the auth-derived owner.

    Attributes:
        name: Short label for the challenge (e.g. "Agua 30 días").
            ``min_length=1`` so empty strings fail fast at the wire
            boundary instead of being caught by the ``NOT NULL`` on the
            DB column.
        description: Optional longer explanation shown in the dashboard.
            Capped at 1024 chars to match the DB column.
        total_days: Target length of the challenge. ``gt=0`` because a
            zero- or negative-day challenge is always a client bug; we
            reject at the wire boundary rather than deferring to the DB
            (which has no CHECK on positivity in v1).
        start_date: The day the challenge begins. ISO-8601 date at the
            wire boundary.
        end_date: Optional end date. Nullable because an active challenge
            may not have been completed yet — only set once the status
            moves to ``completed`` or ``abandoned``. When present, the
            ``model_validator`` below rejects ``end_date < start_date``.
        status: Lifecycle marker. Defaults to ``"active"`` matching the
            ORM / DB default. Explicit values are allowed (so a caller
            can backfill a ``"completed"`` challenge if needed).
    """

    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1024)
    total_days: int = Field(..., gt=0)
    start_date: date
    end_date: date | None = None
    status: ChallengeStatus = "active"

    @model_validator(mode="after")
    def _reject_end_before_start(self) -> ChallengeCreate:
        """Reject ``end_date < start_date`` at the wire boundary.

        Only fires when both dates are present — an in-flight challenge
        without an end date is perfectly valid and must not trigger
        this check. The rule is "an end date that precedes the start
        date is always a client bug"; we catch it as a 422 so the
        frontend sees a consistent validation error shape instead of
        the DB silently accepting a nonsensical row.
        """

        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class ChallengeUpdate(StrictModel):
    """Request body for ``PATCH /api/v1/challenges/{id}``.

    Every field is :class:`~typing.Optional` with ``None`` default so
    partial updates work: handlers call ``model_dump(exclude_unset=True)``
    to collapse the payload to "just what the caller sent", then apply
    those keys to the ORM instance. Server-controlled fields (``id``,
    ``user_id``, ``created_at``) are absent, so ``StrictModel``'s
    ``extra="forbid"`` rejects any attempt to set them from the wire.

    The status FSM is **not** validated here — the handler needs the
    row's *current* status to decide if the transition to the payload
    value is legal (e.g. ``completed`` → ``active`` is forbidden, and
    we can't know ``completed`` without a DB read). Pydantic validators
    only see the payload, so the FSM check lives in the router.

    Attributes:
        name / description / total_days / start_date / end_date /
            status: Same shapes as :class:`ChallengeCreate`, but every
            field is optional so ``PATCH`` can update a single column
            without restating the whole challenge.
    """

    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1024)
    total_days: int | None = Field(None, gt=0)
    start_date: date | None = None
    end_date: date | None = None
    status: ChallengeStatus | None = None

    @model_validator(mode="after")
    def _reject_end_before_start(self) -> ChallengeUpdate:
        """Reject ``end_date < start_date`` when the payload sets both.

        Mirrors :meth:`ChallengeCreate._reject_end_before_start` but
        skips the check when either date is missing from the payload
        — partial updates that only touch one of the two fields cannot
        self-validate the pair (the missing half lives in the DB). The
        router is responsible for the cross-field check when the PATCH
        body brings only one of the two dates; this schema-level guard
        catches the all-in-payload case early.
        """

        if (
            self.start_date is not None
            and self.end_date is not None
            and self.end_date < self.start_date
        ):
            raise ValueError("end_date must be on or after start_date")
        return self


class ChallengeRead(ReadModel):
    """Response body for every ``/api/v1/challenges`` handler.

    Inherits ``from_attributes=True`` via :class:`ReadModel` so the
    handler can pass an ORM instance directly to
    ``ChallengeRead.model_validate(challenge)`` and Pydantic reads the
    declared fields off the mapped object.

    ``user_id`` is intentionally absent. v1 is single-user so the owner
    is implied by the authenticated request; exposing the column would
    leak schema detail the UI does not need and would be the first
    wire-shape change a future multi-user migration has to walk back.

    Attributes:
        id: UUIDv7 primary key.
        name / description / total_days / start_date / end_date /
            status: Wire echo of the ORM columns.
        created_at: Timezone-aware creation timestamp. No
            ``updated_at`` — challenges are append-only (terminal FSM;
            see :class:`~daymark_api.models.challenge.Challenge`).
    """

    id: UUID
    name: str
    description: str | None = None
    total_days: int
    start_date: date
    end_date: date | None = None
    status: ChallengeStatus
    created_at: datetime


__all__ = [
    "ChallengeCreate",
    "ChallengeRead",
    "ChallengeUpdate",
]
