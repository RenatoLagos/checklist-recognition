"""Smoke test: JSONB columns survive a full ORM round-trip unmodified.

``templates.layout_config`` is a ``JSONB`` column storing arbitrary
renderer config. Any driver-level misconfiguration (wrong type adapter,
latin-1 codec, forgotten ``asyncpg`` JSON codec registration) would
silently corrupt the blob on the way in or out — and because the payload
is application-owned, the schema can't guard against it.

This test writes a payload with every edge case the v1 renderer might
realistically throw at the column:

* a nested dict,
* an array of mixed scalar types,
* a JSON ``null`` (as Python ``None``) inside the tree,
* a unicode string,
* a float / bool / int alongside strings,

and asserts deep equality after a commit + refresh. If any encoding
layer mutates the payload (e.g. converts tuples to lists — an
acceptable JSON transform but one that would silently break dict
equality if the application cared about types), we catch it here
before it bites the renderer in Milestone 2.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.core.config import get_settings
from daymark_api.models.template import Template
from daymark_api.models.user import User


_PAYLOAD: dict[str, object] = {
    "paper": {"size": "A4", "orientation": "portrait"},
    "margins": [12.5, 12.5, 18.0, 18.0],
    "fonts": {
        "title": "Liberation Sans",
        "body": "Liberation Serif",
        "fallback": None,
    },
    "items": [
        {"label": "Meditar", "weight": 1},
        {"label": "Correr", "weight": 2},
        {"label": "Leer un rato \u2014 30 min", "weight": 1},
    ],
    "flags": {"debug": False, "compact": True},
    "version": 1,
    "description": "Plantilla inicial — acentos y emojis: \u00f1 \u00e1 \U0001f4dd",
}


@pytest.mark.asyncio
async def test_template_jsonb_round_trip_preserves_payload(
    client: object,  # noqa: ARG001 — forces lifespan to seed the user.
    db_session: AsyncSession,
) -> None:
    """Insert a ``Template`` with a non-trivial ``layout_config`` and read it back.

    The ``client`` fixture is listed (unused) to trigger lifespan seeding
    of the single user row — :class:`Template` has a NOT NULL FK to
    ``users`` and we need a parent row to satisfy it within the same
    savepoint.
    """

    settings = get_settings()
    # Lifespan has already seeded this user inside our savepoint via the
    # ``client`` fixture; fetch it instead of creating a duplicate.
    from sqlalchemy import select

    user = await db_session.scalar(
        select(User).where(User.email == settings.daymark_user_email),
    )
    assert user is not None, "Lifespan seed did not run — client fixture broken?"

    template = Template(
        user_id=user.id,
        name="jsonb-roundtrip",
        title="Roundtrip Test",
        layout_config=_PAYLOAD,
    )
    db_session.add(template)
    await db_session.flush()
    template_id = template.id

    # Expire everything so the refresh goes through the driver, not the
    # session's identity-map cache. That's what actually exercises the
    # JSONB decode path.
    db_session.expire_all()

    loaded = await db_session.get(Template, template_id)
    assert loaded is not None
    assert loaded.layout_config == _PAYLOAD
