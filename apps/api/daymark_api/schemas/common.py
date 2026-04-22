"""Shared Pydantic primitives for every Daymark schema module.

Three concerns are handled here:

* **Typed enums as :class:`~typing.Literal`.** Paper size, language,
  challenge status, template item type, and item result source are all
  closed sets. Expressing them as literals gives us static typing,
  OpenAPI enum metadata, and Pydantic validation in one line — no need
  for a stdlib :class:`enum.Enum` wrapper that would only complicate the
  wire shape.

* **Strict request base (:class:`StrictModel`).** Every request schema
  inherits from this so callers that send unknown fields get a 422
  instead of silently ignored payload. Tightens the contract: if the
  frontend sends ``is_active`` on a PATCH and the spec says it's not
  editable that way, the API rejects the request instead of discarding
  the field.

* **Permissive response base (:class:`ReadModel`).** Response schemas
  inherit from this and use ``from_attributes=True`` so handlers can
  pass ORM instances into ``.model_validate(...)`` without writing
  boilerplate ``model_dump()`` trips through dicts.

The two base classes are a deliberate split — a request body that
accepts undeclared fields is a bug, a response body that gets populated
from an ORM with declared attributes is the expected path. Keeping them
separate means the mistake cannot accidentally propagate.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

PaperSize = Literal["A4", "Letter", "A5"]
"""Closed set of paper sizes the PDF renderer supports.

Matches the blueprint's rendering target and mirrors the free-form
``templates.paper_size`` column values the renderer already knows how
to lay out. Adding a size means updating the renderer first, then this
literal — never the other way around.
"""

Language = Literal["es", "en"]
"""ISO language codes the v1 UI renders.

``es`` (Rioplatense Spanish) is the v1 user's locale; ``en`` is the
fallback for future internationalization. Any other value is rejected
by Pydantic at the request boundary.
"""

ChallengeStatus = Literal["active", "completed", "abandoned"]
"""Finite state machine of a :class:`~daymark_api.models.challenge.Challenge`.

Mirrors the ``ck_challenges_status`` CHECK constraint exactly. Transitions
are enforced at the handler layer (e.g. ``active`` → ``completed`` is
allowed, ``completed`` → ``active`` is not). Keeping the literal aligned
with the DB CHECK means a drift between the two fails tests fast.
"""

TemplateItemType = Literal["checkbox", "text", "number"]
"""Renderer hint for how a template item is laid out on the page.

Drives OCR behavior in M6+: ``checkbox`` triggers tick-box detection,
``text`` routes to handwriting recognition, ``number`` clamps the
OCR output to digits only. Adding a new type means the renderer and
the OCR pipeline must both grow support before this literal does.
"""

ItemResultSource = Literal["cv", "ocr", "manual"]
"""Provenance of an item result (future M6+ use).

``cv`` — computer vision pipeline (checkbox detection, region tagging).
``ocr`` — handwriting / number recognition.
``manual`` — a user corrected the detected value in the UI.

Declared in Phase 1 for consistency; the first schema that uses it
lives in the scan-results routers planned for Milestone 6.
"""


class StrictModel(BaseModel):
    """Base class for **request** schemas.

    Rejects payloads that carry fields outside the declared schema
    (``extra="forbid"``) so typos in the frontend surface as 422 errors
    instead of silently-ignored fields. Every ``...Create`` and
    ``...Update`` schema MUST inherit from this class.
    """

    model_config = ConfigDict(extra="forbid")


class ReadModel(BaseModel):
    """Base class for **response** schemas.

    Enables ``from_attributes=True`` so handlers can call
    ``SchemaCls.model_validate(orm_instance)`` and Pydantic reads the
    declared fields straight off the ORM object. Every ``...Read``
    / response schema MUST inherit from this class so the serialization
    path stays uniform.
    """

    model_config = ConfigDict(from_attributes=True)


class ErrorResponse(ReadModel):
    """Uniform error body shape.

    Every error response the API emits — domain errors, integrity
    violations, explicit 404/409 raises — serializes to this shape
    (``{"detail": "<human-readable message>"}``). Declared here so
    OpenAPI docs can reference a single schema instead of inlining the
    same model on every endpoint.

    Attributes:
        detail: Human-readable error message. Never a dict or list —
            structured error payloads are a future extension point, not
            a v1 concern.
    """

    detail: str


__all__ = [
    "ChallengeStatus",
    "ErrorResponse",
    "ItemResultSource",
    "Language",
    "PaperSize",
    "ReadModel",
    "StrictModel",
    "TemplateItemType",
]
