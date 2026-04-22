"""Pydantic schemas for the ``api/templates`` domain.

This module pins the wire shape of every request and response the
``/api/v1/templates`` router (and, in Phase 3, the nested
``/api/v1/templates/{id}/items`` subroutes) emits. Four classes live here:

* :class:`TemplateItemRead` — response-only nested shape used by
  :class:`TemplateRead`. We declare it in this phase (not the items phase)
  because ``GET /api/v1/templates/{id}`` must already return the embedded
  items array; the create / update / reorder schemas for items are
  deliberately **not** declared yet — those are Phase 3 work.

* :class:`TemplateCreate` — strict request body for ``POST``. Inherits
  :class:`~daymark_api.schemas.common.StrictModel` so undeclared fields
  produce a 422; server-controlled columns (``id``, ``user_id``,
  ``version``, ``is_active``, timestamps) are intentionally absent so a
  client cannot forge them in.

* :class:`TemplateUpdate` — strict request body for ``PATCH``. Every field
  is :class:`~typing.Optional`; handlers MUST use
  ``model_dump(exclude_unset=True)`` so unset keys are ignored and only
  the caller's declared fields are applied. Same server-controlled
  exclusion list as create.

* :class:`TemplateRead` — permissive response body. Inherits
  :class:`~daymark_api.schemas.common.ReadModel` (``from_attributes=True``)
  so the handler can pass the ORM instance directly into
  ``TemplateRead.model_validate(template)``. ``user_id`` is intentionally
  **not** on the wire — v1 is single-user and the field is implied by auth
  context; exposing it would leak schema detail the UI does not need.

Design notes:

* ``layout_config`` is ``dict[str, Any]``. The DB enforces that the column
  is non-null; the extra validator on create rejects non-dict input so a
  mistyped ``[]`` payload fails before reaching SQLAlchemy.
* ``paper_size`` and ``language`` default to ``"A4"`` / ``"es"`` — same
  defaults the ORM and DB carry. Declaring them here keeps the OpenAPI
  schema honest about what the handler will insert when omitted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import Field, field_validator

from daymark_api.schemas.common import (
    Language,
    PaperSize,
    ReadModel,
    StrictModel,
    TemplateItemType,
)


class TemplateItemRead(ReadModel):
    """Response-only shape of a single template item.

    Embedded under :attr:`TemplateRead.items`. Declared in this phase
    because ``GET /api/v1/templates/{id}`` must return the nested items
    array even though the item-editing routes land in Phase 3. Do **not**
    use this schema for item writes — Phase 3 introduces dedicated
    ``TemplateItemCreate`` / ``TemplateItemUpdate`` / reorder schemas.

    Attributes:
        id: Primary key (UUIDv7) of the :class:`~daymark_api.models.template_item.TemplateItem` row.
        label: Short printed text beside the cell (e.g. "Agua 2L").
        description: Optional longer explanation — not always rendered.
        type: One of ``checkbox`` / ``text`` / ``number``. Matches the
            ``ck_template_items_type`` CHECK constraint at the DB level.
        position_index: Rendering order within the parent template;
            non-unique across templates (two templates can each have
            position 0).
        roi_config: JSONB blob of CV region-of-interest hints.
        is_required: Reserved for future validation; unused in v1.
        is_active: Soft-delete flag. Inactive items stay in the DB so
            historical ``item_results`` rows that reference them keep
            their FK valid.
    """

    id: UUID
    label: str
    description: str | None = None
    type: TemplateItemType
    position_index: int
    roi_config: dict[str, Any]
    is_required: bool
    is_active: bool


class TemplateCreate(StrictModel):
    """Request body for ``POST /api/v1/templates``.

    Server-controlled fields (``id``, ``user_id``, ``version``,
    ``is_active``, ``created_at``, ``updated_at``) are intentionally
    absent from this schema. ``StrictModel`` turns any undeclared key in
    the payload into a 422 — that includes those server-controlled names
    — so a client attempting to forge ``user_id`` in the body gets a
    clean validation error rather than silently shadowing the
    auth-derived owner.

    Items are deliberately **not** accepted here. Phase 3 adds the
    nested ``POST /templates/{id}/items`` route; Phase 2 keeps the
    surface tight so create / update / delete on the parent is the only
    concern that ships this milestone.

    Attributes:
        name: Internal identifier shown in dashboards. ``min_length=1``
            so empty strings fail fast at the wire boundary instead of
            being caught by the ``CHECK`` on the DB column.
        title: Large text rendered at the top of every printed page.
        subtitle: Optional second-line header.
        paper_size: Closed literal; defaults match the ORM default.
        language: Closed literal; defaults match the ORM default.
        layout_config: Renderer-specific config blob. Defaults to an
            empty dict so the handler can always pass a dict to the ORM
            — never ``None``. The validator rejects non-dict payloads
            (e.g. ``[]``) before they reach SQLAlchemy.
    """

    name: str = Field(..., min_length=1, max_length=255)
    title: str = Field(..., min_length=1, max_length=255)
    subtitle: str | None = Field(None, max_length=255)
    paper_size: PaperSize = "A4"
    language: Language = "es"
    layout_config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("layout_config", mode="before")
    @classmethod
    def _reject_non_dict_layout(cls, value: Any) -> Any:
        """Reject non-dict ``layout_config`` payloads at the wire boundary.

        Pydantic's default coercion for ``dict[str, Any]`` lets
        ``None`` slip through as an empty dict on some versions and
        rejects list / scalar inputs with an unfriendly error. This
        validator pins the contract: the value must already be a dict
        (or absent, in which case ``default_factory`` supplies ``{}``).
        """

        if not isinstance(value, dict):
            raise ValueError("layout_config must be a JSON object (dict)")
        return value


class TemplateUpdate(StrictModel):
    """Request body for ``PATCH /api/v1/templates/{id}``.

    Every field is :class:`~typing.Optional` with ``None`` default so
    partial updates work: handlers call ``model_dump(exclude_unset=True)``
    to collapse the payload to "just what the caller sent", then apply
    those keys to the ORM instance. Server-controlled fields (``id``,
    ``user_id``, ``version``, ``created_at``, ``updated_at``) are absent,
    so ``StrictModel``'s ``extra="forbid"`` rejects any attempt to set
    them from the wire.

    Note that ``is_active`` **is** editable here (toggling an inactive
    template back to active is valid), whereas ``version`` is **not** —
    version is bumped by the server per ADR-010, never client-driven.

    Attributes:
        name / title / subtitle / paper_size / language / layout_config /
        is_active: Same shapes as :class:`TemplateCreate`, but every
            field is optional so ``PATCH`` can update a single column
            without restating the whole template.
    """

    name: str | None = Field(None, min_length=1, max_length=255)
    title: str | None = Field(None, min_length=1, max_length=255)
    subtitle: str | None = Field(None, max_length=255)
    paper_size: PaperSize | None = None
    language: Language | None = None
    layout_config: dict[str, Any] | None = None
    is_active: bool | None = None

    @field_validator("layout_config", mode="before")
    @classmethod
    def _reject_non_dict_layout(cls, value: Any) -> Any:
        """Same dict-only guard as :class:`TemplateCreate` on partial updates.

        We skip the check when the field was not sent at all (the
        ``exclude_unset`` path in the handler will ignore it regardless);
        an explicit ``None`` is allowed only because Pydantic threads it
        through for "the caller omitted this key". A non-dict non-``None``
        value is rejected so a client cannot downgrade the column to
        ``[]`` or a scalar via PATCH.
        """

        if value is None:
            return value
        if not isinstance(value, dict):
            raise ValueError("layout_config must be a JSON object (dict)")
        return value


class TemplateRead(ReadModel):
    """Response body for every ``/api/v1/templates`` handler.

    Inherits ``from_attributes=True`` via :class:`ReadModel` so the
    handler can pass an ORM instance directly to
    ``TemplateRead.model_validate(template)`` and Pydantic reads the
    declared fields off the mapped object.

    ``user_id`` is intentionally absent. v1 is single-user so the owner
    is implied by the authenticated request; exposing the column would
    leak schema detail the UI does not need and would be the first
    wire-shape change a future multi-user migration has to walk back.

    Attributes:
        id: UUIDv7 primary key.
        name / title / subtitle / paper_size / language: Wire echo of
            the ORM columns.
        version: Current layout version (bumped server-side per
            ADR-010 when layout-affecting fields change).
        layout_config: JSONB blob; always a dict (the ORM column is
            NOT NULL with a ``{}`` server default).
        is_active: Soft-delete flag. Detail reads return the template
            regardless of this value (per ADR-011); list reads filter
            it out unless the caller opts in.
        created_at / updated_at: Timezone-aware timestamps.
        items: Nested :class:`TemplateItemRead` list. Defaults to an
            empty list when no items exist yet so clients can rely on
            the key always being present.
    """

    id: UUID
    name: str
    title: str
    subtitle: str | None = None
    paper_size: PaperSize
    language: Language
    version: int
    layout_config: dict[str, Any]
    is_active: bool
    created_at: datetime
    updated_at: datetime
    items: list[TemplateItemRead] = []


__all__ = [
    "TemplateCreate",
    "TemplateItemRead",
    "TemplateRead",
    "TemplateUpdate",
]
