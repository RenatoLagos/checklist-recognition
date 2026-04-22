"""Pins for the uniform ``{"detail": str}`` error shape.

The spec for ``api/errors`` says every error body the API emits MUST be
serializable as ``{"detail": ...}`` regardless of which layer raised.
FastAPI gives us that shape for free on its built-in error paths (404
on unknown routes, 422 on validation failures, 422 on malformed JSON),
and the handlers registered in :mod:`daymark_api.core.errors`
(``DomainError``, ``IntegrityError``, ``NoResultFound``) reproduce it
byte-for-byte for domain-layer errors so callers see one contract.

These tests pin that contract from the outside:

* **FastAPI-native paths** — malformed JSON, unknown endpoints, Pydantic
  validation errors, and ``extra="forbid"`` rejections — produce bodies
  with the ``detail`` key. We do NOT over-constrain the detail value
  here because FastAPI's internal message format is not part of our
  contract (the *shape* is what the frontend relies on); we only assert
  structural invariants that would actually break a client.
* **Custom handler paths** — a :class:`NotFoundError` raised by our
  handlers MUST produce the same ``{"detail": "Not Found"}`` body that
  FastAPI's default 404 produces, and a :class:`ConflictError` MUST
  produce a 409 with a specific, domain-meaningful detail string.

A regression on any of these assertions would mean a handler started
leaking a different error shape (a raw list, a ``{"error": ...}`` key,
a traceback, etc.) — that breaks every frontend error-surface at once,
which is why these tests exist at the wire boundary rather than inside
individual router files.
"""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.page_instance import PageInstance


@pytest.mark.asyncio
async def test_malformed_json_body_returns_422(client: AsyncClient) -> None:
    """POST with a non-JSON body returns 422 with a ``detail`` key.

    FastAPI's JSON parser raises a :class:`~pydantic.ValidationError`
    *before* any route handler runs when the body cannot be decoded,
    and the framework maps that to 422 (NOT 400). We pin the current
    behavior: future FastAPI upgrades that flipped this to 400 would
    silently change the error contract, and the frontend surface would
    stop matching. The body MUST still carry the ``detail`` key so
    callers parse errors uniformly regardless of whether the failure
    was at the JSON parser, Pydantic validator, or handler layer.
    """

    response = await client.post(
        "/api/v1/templates",
        content="not json",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    body = response.json()
    assert "detail" in body


@pytest.mark.asyncio
async def test_unknown_endpoint_returns_404_with_detail_shape(
    client: AsyncClient,
) -> None:
    """GET on a path no router mounted returns FastAPI's default 404.

    Starlette owns this path — no handler of ours ever runs — so the
    shape is whatever the framework emits. Documenting it with an
    assertion locks the "we don't have an exception handler wrapping
    framework 404s" behavior: if we ever registered a handler for
    :class:`~starlette.exceptions.HTTPException` 404 that changed the
    body, this test would catch it.
    """

    response = await client.get("/api/v1/nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.asyncio
async def test_pydantic_validation_error_returns_422_with_detail_list(
    client: AsyncClient,
) -> None:
    """POST missing a required field returns 422 with a ``detail`` list.

    FastAPI's Pydantic error translation produces ``detail`` as a
    **list** of error dicts (one per failing field). We assert the
    structural shape (``detail`` exists, is a list) but deliberately
    do NOT pin the inner dict keys or messages — Pydantic and FastAPI
    evolve those between versions and pinning them would make the test
    a version-lock trap. The structural contract is what the frontend
    reads, and that's what we guard.
    """

    response = await client.post(
        "/api/v1/templates",
        json={"title": "no name"},  # ``name`` is required
    )

    assert response.status_code == 422
    body = response.json()
    assert "detail" in body
    assert isinstance(body["detail"], list)


@pytest.mark.asyncio
async def test_extra_forbid_rejected_with_422(client: AsyncClient) -> None:
    """POST with an unknown extra field returns 422.

    Every write schema inherits ``extra="forbid"`` from
    :class:`~daymark_api.schemas.common.StrictModel`, so a payload
    carrying an undeclared field (``foo`` here, but it could just as
    well be ``user_id`` — the whole point is that callers cannot
    forge ownership) produces 422. This pins the "strict-by-default"
    contract: loosening ``extra`` anywhere would silently let
    malformed payloads through, which is a security concern for
    ``user_id``-style fields.
    """

    response = await client.post(
        "/api/v1/templates",
        json={
            "name": "with-extra",
            "title": "Valid title",
            "foo": "bar",
        },
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_not_found_error_uses_custom_handler_shape(
    client: AsyncClient,
) -> None:
    """A :class:`NotFoundError` from a handler produces the FastAPI-compatible body.

    When a router raises ``NotFoundError("...")`` the registered
    :func:`~daymark_api.core.errors.domain_error_handler` serializes
    it to ``{"detail": <str>}`` with status 404 — the SAME wire shape
    FastAPI's default 404 produces. Clients cannot distinguish
    "endpoint not mounted" from "row not found for this user" from the
    body alone, which is a deliberate existence-non-leak property
    (ADR-014 / spec: "cross-user access returns 404, not 403").

    A well-formed UUIDv4 that no row matches exercises the custom
    handler path (the template router raises ``NotFoundError("Template
    not found")``); the response still lands with ``{"detail": "..."}``.
    """

    response = await client.get(f"/api/v1/templates/{uuid4()}")

    assert response.status_code == 404
    body = response.json()
    assert "detail" in body
    assert isinstance(body["detail"], str)


@pytest.mark.asyncio
async def test_conflict_error_uses_custom_handler_shape(
    client: AsyncClient,
    db_session: AsyncSession,
    other_user: object,
    make_template: object,
    make_challenge: object,
) -> None:
    """A :class:`ConflictError` from a handler surfaces as 409 with a specific detail.

    Challenge DELETE pre-checks ``page_instances`` that reference the
    challenge (ADR-014). When any exist, the handler raises
    :class:`~daymark_api.core.errors.ConflictError` with a message
    that names the number of referencing rows — a *specific*,
    actionable string the frontend can surface, not the generic
    "Database constraint violated" that the IntegrityError fallback
    would produce. This test exercises the domain-error path (not the
    IntegrityError safety net) by scaffolding a ``PageInstance``
    directly via the ORM *before* the DELETE fires.

    Scaffolding uses the cross-user-aware ``make_template`` /
    ``make_challenge`` factories from conftest, anchored to a
    different user than the authed seed: a PageInstance only needs
    ``template_id`` + ``challenge_id`` + a few required columns to
    trigger the RESTRICT guard, and since we DELETE via the API (which
    is scoped to the seed user), the challenge we DELETE must be owned
    by the seed. We therefore create:

      * a template owned by ``other_user`` (any user works — the
        template is only there to satisfy ``page_instances.template_id``
        RESTRICT),
      * a challenge owned by the **seed user** (this is the row we
        DELETE through the API),
      * a page_instance pointing at both.

    The API-driven DELETE then finds the referencing page_instance and
    raises ``ConflictError`` — the detail string pins the expected
    wording from the handler.
    """

    # Resolve the seeded user (the one the client is authed as).
    from sqlalchemy import select

    from daymark_api.core.config import get_settings
    from daymark_api.models.user import User

    user_email = get_settings().daymark_user_email
    seeded_user = (
        await db_session.execute(select(User).where(User.email == user_email))
    ).scalar_one()

    # Template can belong to any user — page_instances.template_id is a
    # RESTRICT reference, not user-scoped. Parking it on ``other_user``
    # also documents that the test is truly exercising the challenge
    # path, not a same-user data setup shortcut.
    tpl = await make_template(other_user)

    # Challenge MUST belong to the seed user so the API DELETE (which is
    # auth-scoped) can even reach the pre-check.
    challenge = await make_challenge(seeded_user, name="has-pages")

    page = PageInstance(
        template_id=tpl.id,
        template_version=1,
        challenge_id=challenge.id,
        challenge_day=1,
        challenge_total=30,
        display_date="Test",
        iso_date=date.today(),
        qr_payload={},
        pdf_file_path="/tmp/x.pdf",
    )
    db_session.add(page)
    await db_session.flush()

    response = await client.delete(f"/api/v1/challenges/{challenge.id}")

    assert response.status_code == 409
    body = response.json()
    assert "detail" in body
    assert "Cannot delete challenge with existing pages" in body["detail"]
