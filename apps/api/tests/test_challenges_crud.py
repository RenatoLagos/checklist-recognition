"""End-to-end tests for the ``/api/v1/challenges`` CRUD surface.

Every test runs against the disposable test DB via the ``client``
fixture (which fires the real FastAPI lifespan, so the seed user is
guaranteed to exist) and the per-test savepoint-wrapped ``db_session``
fixture (so state from one test never leaks into the next).

Test assertions are pinned at the **wire boundary**: request-in,
response-out. Direct DB assertions (``db_session.get(...)``) only
appear when the test MUST prove a DB-side effect the wire response
does not expose — e.g. "the 409 test needs a page_instance scaffolded
into the DB directly because the page-instance write path doesn't
exist yet".

The 409-on-RESTRICT test (ADR-014) is the interesting case: the
challenge cannot be hard-deleted while page_instances still reference
it. To exercise that guardrail without the page-instance API (which
ships in a later milestone), the test scaffolds both a Template and a
PageInstance via the ORM directly — :class:`PageInstance` has
``ON DELETE RESTRICT`` on both ``template_id`` and ``challenge_id``,
so the supporting template is mandatory scaffolding, not accidental.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.challenge import Challenge
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.template import Template
from daymark_api.models.user import User


async def _create_challenge_via_api(
    client: AsyncClient,
    *,
    name: str = "Ch",
    total_days: int = 30,
    start_date: str = "2026-01-01",
    **overrides: object,
) -> dict[str, Any]:
    """POST a challenge and return the parsed JSON body.

    Helper that keeps individual tests focused on the behavior they
    care about — most tests need a seeded challenge but not the POST
    payload gymnastics that produce it.
    """

    payload: dict[str, object] = {
        "name": name,
        "total_days": total_days,
        "start_date": start_date,
        **overrides,
    }
    response = await client.post("/api/v1/challenges", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_create_challenge_returns_201_with_shape(client: AsyncClient) -> None:
    """POST with a valid body returns 201 and the pinned :class:`ChallengeRead` shape."""

    payload = {
        "name": "Agua 30 días",
        "description": "2L al día",
        "total_days": 30,
        "start_date": "2026-01-01",
        "end_date": "2026-01-30",
        "status": "active",
    }
    response = await client.post("/api/v1/challenges", json=payload)

    assert response.status_code == 201, response.text
    body = response.json()

    # Server-assigned fields populated.
    assert isinstance(body["id"], str) and len(body["id"]) == 36
    assert isinstance(body["created_at"], str)

    # Echo of the request.
    assert body["name"] == "Agua 30 días"
    assert body["description"] == "2L al día"
    assert body["total_days"] == 30
    assert body["start_date"] == "2026-01-01"
    assert body["end_date"] == "2026-01-30"
    assert body["status"] == "active"

    # ``user_id`` is deliberately not on the wire (v1 single-user).
    assert "user_id" not in body


@pytest.mark.asyncio
async def test_create_rejects_end_date_before_start_date(
    client: AsyncClient,
) -> None:
    """POST with ``end_date < start_date`` returns 422.

    The schema's ``model_validator`` catches this at the wire boundary
    so the DB never sees a nonsensical row. A 422 with the guard
    message proves the validator — not an accidental 500 from the DB
    — is the thing enforcing the rule.
    """

    payload = {
        "name": "Inverted",
        "total_days": 10,
        "start_date": "2026-03-10",
        "end_date": "2026-03-05",
    }
    response = await client.post("/api/v1/challenges", json=payload)

    assert response.status_code == 422
    assert "end_date" in response.text
    assert "start_date" in response.text


@pytest.mark.asyncio
async def test_create_rejects_negative_total_days(client: AsyncClient) -> None:
    """POST with ``total_days <= 0`` returns 422.

    ``Field(gt=0)`` on the schema guarantees a strictly positive
    integer. Zero and negative days are both caught; we pin the
    negative case explicitly because "zero is fine" is a common
    off-by-one the frontend might try.
    """

    payload = {
        "name": "Nope",
        "total_days": -1,
        "start_date": "2026-01-01",
    }
    response = await client.post("/api/v1/challenges", json=payload)

    assert response.status_code == 422
    assert "total_days" in response.text


@pytest.mark.asyncio
async def test_create_rejects_client_provided_user_id(client: AsyncClient) -> None:
    """POST with a ``user_id`` in the body must return 422.

    :class:`~daymark_api.schemas.challenges.ChallengeCreate` inherits
    ``extra="forbid"`` from :class:`StrictModel`, so any undeclared
    field — including the server-controlled ``user_id`` — causes a
    validation error. This is the guardrail against client-supplied
    forged ownership.
    """

    import uuid as _uuid

    payload = {
        "name": "Forge",
        "total_days": 10,
        "start_date": "2026-01-01",
        "user_id": str(_uuid.uuid4()),
    }
    response = await client.post("/api/v1/challenges", json=payload)

    assert response.status_code == 422
    assert "user_id" in response.text


@pytest.mark.asyncio
async def test_list_challenges_orders_by_created_at_desc(
    client: AsyncClient,
) -> None:
    """``GET /challenges`` returns rows newest-first (``created_at DESC``)."""

    first = await _create_challenge_via_api(client, name="first", start_date="2026-01-01")
    second = await _create_challenge_via_api(client, name="second", start_date="2026-02-01")
    third = await _create_challenge_via_api(client, name="third", start_date="2026-03-01")

    response = await client.get("/api/v1/challenges")
    assert response.status_code == 200

    ids_in_order = [row["id"] for row in response.json()]
    # Most recent first — the POST order matches insertion order, so the
    # expected wire order is reversed.
    assert ids_in_order[:3] == [third["id"], second["id"], first["id"]]


@pytest.mark.asyncio
async def test_get_challenge_by_id(client: AsyncClient) -> None:
    """``GET /challenges/{id}`` returns the pinned :class:`ChallengeRead` shape."""

    created = await _create_challenge_via_api(
        client,
        name="single",
        total_days=7,
        start_date="2026-05-01",
    )

    response = await client.get(f"/api/v1/challenges/{created['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == created["id"]
    assert body["name"] == "single"
    assert body["total_days"] == 7
    assert body["start_date"] == "2026-05-01"
    assert body["status"] == "active"


@pytest.mark.asyncio
async def test_patch_partial_leaves_untouched_fields(
    client: AsyncClient,
) -> None:
    """PATCH with a single key must leave every other column untouched.

    Pins the :meth:`model_dump(exclude_unset=True)` contract: omitted
    fields in the request body MUST NOT overwrite existing column
    values with :class:`None`.
    """

    created = await _create_challenge_via_api(
        client,
        name="orig-name",
        total_days=15,
        start_date="2026-04-01",
        description="orig desc",
    )

    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"name": "new-name"},
    )
    assert response.status_code == 200
    body = response.json()

    # Changed.
    assert body["name"] == "new-name"
    # Untouched.
    assert body["total_days"] == 15
    assert body["start_date"] == "2026-04-01"
    assert body["description"] == "orig desc"
    assert body["status"] == "active"


@pytest.mark.asyncio
async def test_patch_active_to_completed_succeeds(client: AsyncClient) -> None:
    """``active → completed`` is an allowed FSM transition."""

    created = await _create_challenge_via_api(client, name="finisher")

    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "completed"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_patch_active_to_abandoned_succeeds(client: AsyncClient) -> None:
    """``active → abandoned`` is an allowed FSM transition."""

    created = await _create_challenge_via_api(client, name="quitter")

    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "abandoned"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "abandoned"


@pytest.mark.asyncio
async def test_patch_completed_to_active_returns_422(client: AsyncClient) -> None:
    """``completed → active`` is a forbidden FSM transition.

    Once a challenge is terminal, it stays terminal — the frontend
    should spawn a new challenge, not resurrect an old one. The 422
    detail names both states so the frontend can surface a specific
    error.
    """

    created = await _create_challenge_via_api(client, name="cant-resume")

    # Move to completed first.
    complete = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "completed"},
    )
    assert complete.status_code == 200

    # Attempt to resurrect.
    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "active"},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "completed" in detail
    assert "active" in detail


@pytest.mark.asyncio
async def test_patch_abandoned_to_completed_returns_422(
    client: AsyncClient,
) -> None:
    """``abandoned → completed`` is a forbidden cross-terminal transition.

    The two terminal states are absorbing AND mutually exclusive —
    the FSM forbids jumping between them.
    """

    created = await _create_challenge_via_api(client, name="cant-cross")

    abandon = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "abandoned"},
    )
    assert abandon.status_code == 200

    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"status": "completed"},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "abandoned" in detail
    assert "completed" in detail


@pytest.mark.asyncio
async def test_patch_end_date_alone_that_would_make_end_before_start_returns_422(
    client: AsyncClient,
) -> None:
    """PATCH with only ``end_date`` that lands before the stored ``start_date`` → 422.

    Exercises the router's :func:`_validate_post_merge_dates` helper:
    the schema-level ``model_validator`` on
    :class:`~daymark_api.schemas.challenges.ChallengeUpdate` only fires
    when BOTH dates are in the payload (because a Pydantic validator
    can only see what the caller sent). A PATCH body that touches only
    ``end_date`` slips past the schema guard; without the router-level
    post-merge re-check, we'd silently COMMIT a nonsensical
    ``end_date < start_date`` row.

    This test pins the router guard: create a challenge with
    ``start_date = today`` and ``end_date = today + 30`` (both valid
    together), then PATCH with ``end_date = today - 1`` (no
    ``start_date`` in the body). The merged pair would violate
    ``start_date <= end_date``, so the router returns 422 with the
    exact detail message the schema-level check produces. The error
    shape stays consistent across the two validation layers so the
    frontend never has to branch on "which check caught it".
    """

    today = date.today()
    created = await _create_challenge_via_api(
        client,
        name="post-merge-check",
        total_days=30,
        start_date=today.isoformat(),
        end_date=(today + timedelta(days=30)).isoformat(),
    )
    # Sanity: the pair is valid at create time.
    assert created["start_date"] == today.isoformat()
    assert created["end_date"] == (today + timedelta(days=30)).isoformat()

    # PATCH only end_date with a value that predates the stored start.
    bad_end = today - timedelta(days=1)
    response = await client.patch(
        f"/api/v1/challenges/{created['id']}",
        json={"end_date": bad_end.isoformat()},
    )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "end_date" in detail
    assert "start_date" in detail

    # The challenge stayed untouched — the router raised BEFORE the
    # ORM mutation landed.
    readback = await client.get(f"/api/v1/challenges/{created['id']}")
    assert readback.status_code == 200
    body = readback.json()
    assert body["start_date"] == today.isoformat()
    assert body["end_date"] == (today + timedelta(days=30)).isoformat()


@pytest.mark.asyncio
async def test_delete_challenge_no_pages_returns_204(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """DELETE on an unreferenced challenge returns 204 and hard-deletes the row.

    Verifies ADR-014's "hard delete when nothing references it" path:
    the row must vanish from the DB (no soft-delete flag like
    templates) and the response carries no body.
    """

    created = await _create_challenge_via_api(client, name="del-me")

    response = await client.delete(f"/api/v1/challenges/{created['id']}")
    assert response.status_code == 204
    assert response.content == b""

    # Row is GONE (hard delete).
    row = await db_session.get(Challenge, created["id"])
    assert row is None


@pytest.mark.asyncio
async def test_delete_challenge_with_page_instance_returns_409(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """DELETE on a challenge referenced by a page_instance returns 409.

    ADR-014: challenge DELETE is hard, but when ``page_instances``
    still reference it the FK would raise
    :class:`~sqlalchemy.exc.IntegrityError` at commit time. We
    pre-check with ``SELECT COUNT(*)`` and raise ``ConflictError``
    directly so the 409 carries a specific, actionable detail (not
    the generic "Database constraint violated" from the IntegrityError
    fallback).

    Scaffolding is done via direct ORM inserts because Phase 4 does
    not ship a page-instance write path. :class:`PageInstance` has
    ``ON DELETE RESTRICT`` on both ``template_id`` and
    ``challenge_id``, so we need a Template too; we create both inline.
    """

    # Seed a challenge via the API so the user-scope is clean.
    created = await _create_challenge_via_api(client, name="has-pages")

    # Find the seeded user (the challenge's owner) — needed to anchor
    # the supporting template into the same user-scope.
    from daymark_api.core.config import get_settings
    from sqlalchemy import select

    user_email = get_settings().daymark_user_email
    seeded_user = (
        await db_session.execute(select(User).where(User.email == user_email))
    ).scalar_one()

    other_template = Template(
        user_id=seeded_user.id,
        name="tpl for 409 test",
        title="t",
        paper_size="A4",
        language="es",
        version=1,
        layout_config={},
        is_active=True,
    )
    db_session.add(other_template)
    await db_session.flush()

    page = PageInstance(
        template_id=other_template.id,
        template_version=1,
        challenge_id=created["id"],
        challenge_day=1,
        challenge_total=30,
        display_date="Test",
        iso_date=date.today(),
        qr_payload={},
        pdf_file_path="/tmp/x.pdf",
    )
    db_session.add(page)
    await db_session.commit()

    response = await client.delete(f"/api/v1/challenges/{created['id']}")
    assert response.status_code == 409
    detail = response.json()["detail"]
    # Specific message — not the generic IntegrityError fallback.
    assert "existing pages" in detail
    assert "page_instance" in detail

    # Row still present: the DELETE was refused.
    row = await db_session.get(Challenge, created["id"])
    assert row is not None


@pytest.mark.asyncio
async def test_cross_user_challenge_returns_404(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """A challenge owned by a different user must return 404, not 403.

    Seeds a second :class:`User` row directly via the ORM (no fixture
    — Phase 5 will centralize multi-user fixtures), inserts a
    challenge owned by that user, and confirms the authenticated
    request cannot see it on GET by ID. Returning 404 (not 403) is the
    existence-non-leak rule: a 403 would confirm the challenge exists
    but is off-limits, which is exactly the information a cross-tenant
    probe is looking for.
    """

    other_user = User(email="other-ch@test.com", display_name="other")
    db_session.add(other_user)
    await db_session.commit()

    other_challenge = Challenge(
        user_id=other_user.id,
        name="not-yours",
        total_days=10,
        start_date=date(2026, 6, 1),
        status="active",
    )
    db_session.add(other_challenge)
    await db_session.commit()

    response = await client.get(f"/api/v1/challenges/{other_challenge.id}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Challenge not found"}


@pytest.mark.asyncio
async def test_user_id_never_in_challenge_response(client: AsyncClient) -> None:
    """Every ``/challenges`` response must omit ``user_id`` from its body.

    Covers list, detail, and create paths. Keeping ``user_id`` off the
    wire is the first thing a multi-user migration will have to walk
    back if it leaks; the test pins it for all three response paths so
    a future handler change cannot silently expose it.
    """

    created = await _create_challenge_via_api(client, name="no-uid")
    assert "user_id" not in created

    list_response = await client.get("/api/v1/challenges")
    assert list_response.status_code == 200
    for row in list_response.json():
        assert "user_id" not in row

    detail_response = await client.get(f"/api/v1/challenges/{created['id']}")
    assert detail_response.status_code == 200
    assert "user_id" not in detail_response.json()
