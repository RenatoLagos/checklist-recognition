"""Pydantic schemas for the ``api/templates`` domain.

**Checkbox-only invariant (post-M7 polish, ADR-039 promoted):** these
schemas no longer carry a ``type`` discriminator on items. Every
template item is implicitly a checkbox; the field has been removed
from the request bodies and the read model. Migration 0006 dropped
the underlying ``template_items.type`` column. See
``docs/DB_SCHEMA.md`` for the schema-level history.

This module pins the wire shape of every request and response the
``/api/v1/templates`` router (plus the nested
``/api/v1/templates/{id}/items`` subroutes) emits. Seven classes live here:

* :class:`TemplateItemRead` — response-only nested shape used by
  :class:`TemplateRead`. Declared alongside the template schemas because
  ``GET /api/v1/templates/{id}`` must return the embedded items array.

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

* :class:`TemplateItemCreate` — strict request body for ``POST
  /templates/{id}/items``. ``template_id`` is NOT accepted from the wire
  — it's derived from the path parameter — and server-controlled fields
  (``id``, ``is_active``, ``created_at``) are intentionally absent so
  ``extra="forbid"`` rejects any forged value.

* :class:`TemplateItemUpdate` — strict request body for ``PATCH
  /templates/{id}/items/{item_id}``. Every field is optional; the handler
  applies ``model_dump(exclude_unset=True)`` so omitted keys leave the
  column untouched (the same contract as :class:`TemplateUpdate`).

* :class:`TemplateItemReorderRequest` / :class:`TemplateItemReorderEntry`
  — the full-reorder payload for ``POST /templates/{id}/items/reorder``.
  Per ADR-012 we do NOT enforce position_index uniqueness at the DB
  level; instead, the validator on :class:`TemplateItemReorderRequest`
  rejects duplicate IDs and duplicate position_index values at the wire
  boundary, and the handler rejects partial payloads (any payload that
  does not cover the full set of template items) with a 422.

Design notes:

* ``layout_config`` and ``roi_config`` are ``dict[str, Any]``. The DB
  enforces the columns as non-null; the validators reject non-dict input
  at the wire boundary so mistyped ``[]`` payloads fail before reaching
  SQLAlchemy.
* ``paper_size`` and ``language`` default to ``"A4"`` / ``"es"`` — same
  defaults the ORM and DB carry. Declaring them here keeps the OpenAPI
  schema honest about what the handler will insert when omitted.
* ``position_index`` on :class:`TemplateItemCreate` is **optional**:
  omitted means "append" — the handler computes the next ``max + 1`` (or
  ``0`` when the template has no items). Explicit values are honored as
  provided.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from daymark_pdf_engine import PdfVariant
from pydantic import Field, field_validator, model_validator

from daymark_api.schemas.common import (
    Language,
    PaperSize,
    ReadModel,
    StrictModel,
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
    position_index: int
    roi_config: dict[str, Any]
    is_required: bool
    is_active: bool
    # Per-item weekday filter (post-M10 follow-up). 7-bit bitmask:
    # bit 0 = Monday … bit 6 = Sunday (matches
    # ``datetime.date.weekday()``). ``127`` = all days (legacy default).
    weekdays_mask: int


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
    # 3 PDF variants (Phase 4). Defaults to ``'default'`` to match the
    # ORM / DB server_default. Pydantic enforces the closed set; the
    # DB CHECK ``ck_templates_pdf_variant`` is the authoritative copy.
    pdf_variant: PdfVariant = "default"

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
    # 3 PDF variants (Phase 4) — ``None`` means "do not touch this
    # column"; an explicit value (validated against the closed set)
    # updates the row. ``exclude_unset`` in the handler turns missing
    # keys into a no-op on the column, same contract as the other
    # PATCH-friendly fields above.
    pdf_variant: PdfVariant | None = None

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
    # 3 PDF variants (Phase 4) — wire-level enum mirrors
    # ``ck_templates_pdf_variant`` exactly. Frontend reads this to drive
    # the variant <Select> on the template editor.
    pdf_variant: PdfVariant
    created_at: datetime
    updated_at: datetime
    items: list[TemplateItemRead] = []


class TemplateItemCreate(StrictModel):
    """Request body for ``POST /api/v1/templates/{template_id}/items``.

    The parent template is resolved from the path parameter
    (``{template_id}``) and never read from the body — we therefore omit
    ``template_id`` from this schema so ``extra="forbid"`` rejects any
    client attempt to forge it. Server-controlled columns (``id``,
    ``is_active``, ``created_at``) are likewise absent: ``is_active``
    defaults to ``True`` at the DB level for fresh rows and can only be
    mutated later via :class:`TemplateItemUpdate`.

    Attributes:
        label: Short printed text beside the cell (e.g. "Agua 2L"). The
            DB column tolerates up to 255 chars; ``min_length=1`` keeps
            empty strings from reaching the INSERT.
        description: Optional longer explanation. Capped at 1024 chars to
            match the DB column.
        position_index: Rendering order. **Optional**: ``None`` means
            "append to the end" — the handler computes the next ``max + 1``
            (or ``0`` when the template has no items yet). An explicit
            non-negative integer is honored as-is; ADR-012 does NOT
            enforce uniqueness at the DB level, so collisions with
            existing rows are the caller's responsibility.
        roi_config: JSONB blob of CV region-of-interest hints. Defaults
            to an empty dict so the DB INSERT always has a non-null value;
            the validator rejects non-dict payloads at the wire boundary.
        is_required: Reserved for future validation rules; unused in v1
            but declared so the schema matches the DB column shape.
    """

    label: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1024)
    position_index: int | None = Field(None, ge=0)
    roi_config: dict[str, Any] = Field(default_factory=dict)
    is_required: bool = False
    # Per-item weekday filter (post-M10 follow-up). 7-bit bitmask:
    # bit 0 = Monday … bit 6 = Sunday (matches
    # ``datetime.date.weekday()``). ``127`` (all days) is the
    # backwards-compatible default — drop it to anything else only
    # when the caller explicitly wants the item to skip some days.
    # The DB CHECK ``ck_template_items_weekdays_mask`` (migration
    # 0009) is the authoritative bound.
    weekdays_mask: int = Field(default=127, ge=0, le=127)

    @field_validator("roi_config", mode="before")
    @classmethod
    def _reject_non_dict_roi(cls, value: Any) -> Any:
        """Reject non-dict ``roi_config`` payloads at the wire boundary.

        Same reasoning as :meth:`TemplateCreate._reject_non_dict_layout`:
        Pydantic's default coercion is too permissive for JSONB blob
        columns. Forcing dict-only here keeps SQLAlchemy from ever
        receiving a list or scalar for what the DB expects as an object.
        """

        if not isinstance(value, dict):
            raise ValueError("roi_config must be a JSON object (dict)")
        return value


class TemplateItemUpdate(StrictModel):
    """Request body for ``PATCH /api/v1/templates/{template_id}/items/{item_id}``.

    Every field is :class:`~typing.Optional` with ``None`` default so
    partial updates work: handlers call ``model_dump(exclude_unset=True)``
    to collapse the payload to "just what the caller sent", then apply
    those keys to the ORM instance. ``template_id`` is absent from this
    schema — items cannot be moved between templates via PATCH; the
    frontend does that by DELETE-ing and re-POSTing.

    Attributes:
        label / description / position_index / roi_config /
        is_required / is_active: Same shapes as
        :class:`TemplateItemCreate`, but every field is optional so
        ``PATCH`` can update a single column without restating the whole
        item. ``is_active`` is editable here (a caller can soft-hide an
        item by flipping it to False), but note ADR-011 says items are
        hard-deleted in v1 — the field exists primarily for forward
        compatibility with future soft-delete semantics.
    """

    label: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1024)
    position_index: int | None = Field(None, ge=0)
    roi_config: dict[str, Any] | None = None
    is_required: bool | None = None
    is_active: bool | None = None
    # Per-item weekday filter — ``None`` means "do not touch this
    # column" (matches the partial-update contract every other PATCH
    # field uses). An explicit value is bounded to ``[0, 127]``;
    # ``exclude_unset`` in the handler turns missing keys into a
    # no-op, identical to the other optional fields above.
    weekdays_mask: int | None = Field(default=None, ge=0, le=127)

    @field_validator("roi_config", mode="before")
    @classmethod
    def _reject_non_dict_roi(cls, value: Any) -> Any:
        """Same dict-only guard as :class:`TemplateItemCreate` on partial updates.

        Allows ``None`` so omitted keys thread through ``exclude_unset``
        cleanly; rejects any non-``None`` non-dict input so a client
        cannot downgrade the column to ``[]`` or a scalar via PATCH.
        """

        if value is None:
            return value
        if not isinstance(value, dict):
            raise ValueError("roi_config must be a JSON object (dict)")
        return value


class TemplateItemReorderEntry(StrictModel):
    """A single ``(id, position_index)`` pair inside a reorder request.

    Attributes:
        id: UUIDv7 of an existing :class:`~daymark_api.models.template_item.TemplateItem`
            row that belongs to the parent template resolved from the
            path parameter. The handler enforces "belongs to parent";
            this schema only ensures the value parses as a UUID.
        position_index: Target rendering position for the row identified
            by ``id``. Must be ``>= 0``. Cross-entry uniqueness
            (no two entries at the same index) is enforced at the
            :class:`TemplateItemReorderRequest` validator, not here.
    """

    id: UUID
    position_index: int = Field(..., ge=0)


class TemplateItemReorderRequest(StrictModel):
    """Full-reorder payload for ``POST /templates/{id}/items/reorder``.

    Per ADR-012 this is a **full** reorder — the payload MUST cover every
    active item of the parent template. Partial reorders are not
    supported; the handler returns 422 when the payload set does not
    exactly match the DB set. We do NOT enforce a DB-level UNIQUE on
    ``(template_id, position_index)`` (the full-rewrite UPDATE path would
    briefly violate it mid-transaction), so duplicate-position and
    duplicate-id validation lives here at the schema boundary.

    Attributes:
        items: The list of ``(id, position_index)`` reassignments. The
            ``min_length=1`` guard keeps empty payloads from reaching the
            handler (an empty reorder is always wrong — either the
            template has no items and the call is pointless, or the
            caller dropped items from the payload by accident).

    Validators:
        :meth:`_reject_duplicates` — collision detection on both ``id``
            and ``position_index``. A duplicate ID means the caller
            accidentally asked to move the same row to two different
            positions; a duplicate position_index would leave two items
            fighting for the same slot (ADR-012 explicitly disallows
            this at the app layer, since the DB is not enforcing it).
    """

    items: list[TemplateItemReorderEntry] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _reject_duplicates(self) -> TemplateItemReorderRequest:
        """Reject duplicate IDs or duplicate position_index values.

        Two distinct duplicate checks:

        1. **Duplicate IDs** — the same item cannot appear twice in the
           reorder list. Caught here so the handler never has to decide
           which of two conflicting positions "wins" for the same row.
        2. **Duplicate position_index** — two different items cannot be
           mapped to the same final slot. Since ADR-012 removed the DB
           UNIQUE on ``(template_id, position_index)``, this is the
           only layer that catches the clash before the COMMIT.

        Both are 422 at the wire boundary (Pydantic converts the
        :class:`ValueError` to a validation error automatically).
        """

        ids = [entry.id for entry in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate item ids in reorder payload")

        positions = [entry.position_index for entry in self.items]
        if len(set(positions)) != len(positions):
            raise ValueError("duplicate position_index values in reorder payload")

        return self


__all__ = [
    "TemplateCreate",
    "TemplateItemCreate",
    "TemplateItemRead",
    "TemplateItemReorderEntry",
    "TemplateItemReorderRequest",
    "TemplateItemUpdate",
    "TemplateRead",
    "TemplateUpdate",
]
