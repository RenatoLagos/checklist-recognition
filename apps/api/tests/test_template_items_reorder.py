"""End-to-end tests for ``POST /templates/{id}/items/reorder``.

Reorder is a **full** reorder per ADR-012 — every active item of the
template MUST appear in the payload, positions must be unique, and the
whole operation MUST be atomic (all row UPDATEs + the parent version
bump either land together or roll back together). These tests pin that
contract end-to-end, including the critical atomicity case: forcing a
flush to raise mid-loop and asserting the DB is unchanged.

ADR-012 rules (locked):

* Full reorder only — payload set MUST match the DB set for the
  template. Any missing / foreign ID → 422 with descriptive detail.
* Duplicate IDs and duplicate positions rejected at the schema layer.
* No DB UNIQUE on ``(template_id, position_index)`` — the full-rewrite
  path briefly violates it. App-layer validation only.
* All per-row UPDATEs ride inside a SAVEPOINT opened with
  ``session.begin_nested()`` so partial failures roll back cleanly.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.template_item import TemplateItem


async def _create_template(client: AsyncClient) -> dict[str, Any]:
    """Create a blank template and return the parsed JSON body."""

    response = await client.post(
        "/api/v1/templates",
        json={"name": "reorder-host", "title": "Reorder Host"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_item(
    client: AsyncClient,
    template_id: str,
    *,
    label: str,
    position_index: int,
) -> dict[str, Any]:
    """Create an item at an explicit position and return the parsed JSON."""

    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={
            "label": label,
            "type": "checkbox",
            "position_index": position_index,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_three_items(
    client: AsyncClient,
    template_id: str,
) -> list[dict[str, Any]]:
    """Seed items at positions 0, 1, 2 and return them in that order."""

    return [
        await _create_item(client, template_id, label="a", position_index=0),
        await _create_item(client, template_id, label="b", position_index=1),
        await _create_item(client, template_id, label="c", position_index=2),
    ]


@pytest.mark.asyncio
async def test_reorder_swaps_two_items_atomically(client: AsyncClient) -> None:
    """Happy path: send a full payload with shuffled positions, assert result.

    Given three items at positions 0/1/2, the payload swaps items 0 and
    2 (keeping the middle one at 1). The response MUST return the items
    in the new position order so the frontend can render directly from
    it without another GET.
    """

    template = await _create_template(client)
    items = await _seed_three_items(client, template["id"])
    a, b, c = items[0], items[1], items[2]

    response = await client.post(
        f"/api/v1/templates/{template['id']}/items/reorder",
        json={
            "items": [
                {"id": a["id"], "position_index": 2},
                {"id": b["id"], "position_index": 1},
                {"id": c["id"], "position_index": 0},
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # Response is sorted by new position_index ascending.
    assert [row["id"] for row in body] == [c["id"], b["id"], a["id"]]
    assert [row["position_index"] for row in body] == [0, 1, 2]

    # A subsequent GET on the parent must see the same ordering
    # embedded under ``items`` — the write was actually committed.
    detail = await client.get(f"/api/v1/templates/{template['id']}")
    assert detail.status_code == 200
    embedded = detail.json()["items"]
    by_id = {row["id"]: row["position_index"] for row in embedded}
    assert by_id[a["id"]] == 2
    assert by_id[b["id"]] == 1
    assert by_id[c["id"]] == 0


@pytest.mark.asyncio
async def test_reorder_bumps_template_version(client: AsyncClient) -> None:
    """A successful reorder increments the parent template's ``version``.

    Reorder is an item mutation → per ADR-010/013 the parent is a new
    layout version. This test checks the bump explicitly so a
    regression (e.g. the handler forgetting to call
    ``bump_template_version`` inside the savepoint) fails fast.
    """

    template = await _create_template(client)
    items = await _seed_three_items(client, template["id"])

    # After three item creates, the parent is at version 1 + 3 = 4.
    parent_pre = await client.get(f"/api/v1/templates/{template['id']}")
    version_before = parent_pre.json()["version"]
    assert version_before == 4

    response = await client.post(
        f"/api/v1/templates/{template['id']}/items/reorder",
        json={
            "items": [
                {"id": items[0]["id"], "position_index": 1},
                {"id": items[1]["id"], "position_index": 2},
                {"id": items[2]["id"], "position_index": 0},
            ],
        },
    )
    assert response.status_code == 200

    parent_post = await client.get(f"/api/v1/templates/{template['id']}")
    assert parent_post.json()["version"] == version_before + 1


@pytest.mark.asyncio
async def test_reorder_rejects_duplicate_positions_at_schema_layer(
    client: AsyncClient,
) -> None:
    """Two entries at the same ``position_index`` MUST fail at Pydantic validation.

    ADR-012 removed the DB UNIQUE on ``(template_id, position_index)``,
    so the schema validator is the ONLY layer catching duplicate
    positions. If this test regresses, two items could end up at the
    same slot and rendering becomes non-deterministic.
    """

    template = await _create_template(client)
    items = await _seed_three_items(client, template["id"])

    response = await client.post(
        f"/api/v1/templates/{template['id']}/items/reorder",
        json={
            "items": [
                {"id": items[0]["id"], "position_index": 1},
                {"id": items[1]["id"], "position_index": 1},  # collision
                {"id": items[2]["id"], "position_index": 2},
            ],
        },
    )
    assert response.status_code == 422
    # Pydantic wraps validator messages under ``detail``.
    assert "duplicate position_index" in response.text


@pytest.mark.asyncio
async def test_reorder_rejects_missing_items(client: AsyncClient) -> None:
    """Payload that omits one DB item MUST return 422 "does not cover all items".

    Full-reorder only: if the caller forgets an item, the handler's
    set-equality check catches it and returns a descriptive 422.
    Accepting partial payloads would leave orphaned items at their
    old positions, silently breaking the full-rewrite invariant.
    """

    template = await _create_template(client)
    items = await _seed_three_items(client, template["id"])

    # Omit items[2] entirely.
    response = await client.post(
        f"/api/v1/templates/{template['id']}/items/reorder",
        json={
            "items": [
                {"id": items[0]["id"], "position_index": 0},
                {"id": items[1]["id"], "position_index": 1},
            ],
        },
    )
    assert response.status_code == 422
    assert "does not cover all items" in response.text


@pytest.mark.asyncio
async def test_reorder_rejects_foreign_item_id(client: AsyncClient) -> None:
    """Payload containing an ID that belongs to another template MUST fail.

    Covers two related failure modes:

    1. A genuinely unknown UUID (item deleted or never existed) → the
       set-equality check sees it as "unknown" and returns 422.
    2. An item that does exist but under a DIFFERENT template → same
       rejection. The handler's foreign-item guard is the user-
       scoping equivalent for the items layer.
    """

    tpl_a = await _create_template(client)
    tpl_b_response = await client.post(
        "/api/v1/templates",
        json={"name": "b", "title": "B"},
    )
    assert tpl_b_response.status_code == 201
    tpl_b = tpl_b_response.json()

    items_a = await _seed_three_items(client, tpl_a["id"])
    item_in_b = await _create_item(client, tpl_b["id"], label="b0", position_index=0)

    # Include an id that belongs to template B in template A's reorder
    # payload. The set-equality check must catch it as "unknown for A".
    response = await client.post(
        f"/api/v1/templates/{tpl_a['id']}/items/reorder",
        json={
            "items": [
                {"id": items_a[0]["id"], "position_index": 0},
                {"id": items_a[1]["id"], "position_index": 1},
                {"id": item_in_b["id"], "position_index": 2},  # foreign
            ],
        },
    )
    assert response.status_code == 422
    assert "does not cover all items" in response.text


@pytest.mark.asyncio
async def test_reorder_atomicity_on_failure(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Force a failure mid-loop and assert the DB is unchanged.

    **This is the critical test.** Without forcing a failure, a test
    that merely asserts the happy-path final state would PASS even if
    the SAVEPOINT were missing — partial writes would never appear in
    a well-formed payload.

    Strategy:

    1. Seed three items at positions 0/1/2 (labels a/b/c).
    2. Patch ``AsyncSession.flush`` to raise ``RuntimeError`` on its
       second invocation after the patch is installed. The reorder
       handler calls ``flush`` once per item inside its SAVEPOINT
       loop, so the second flush — i.e. during item #2's UPDATE —
       raises. item #1's UPDATE was already flushed at that point.
    3. Issue the reorder call. Expect a 5xx from the un-caught
       RuntimeError (FastAPI translates unhandled exceptions into a
       500 response).
    4. Re-fetch every item via ``db_session`` (using a fresh
       ``session.execute`` so the ORM identity-map doesn't hand back
       stale values) and assert every position_index matches its
       PRE-reorder value. If the SAVEPOINT rollback had NOT fired,
       item #1 would show its new (flushed) position_index.
    """

    template = await _create_template(client)
    items = await _seed_three_items(client, template["id"])
    # Capture expected pre-reorder positions by id.
    expected_by_id = {
        items[0]["id"]: 0,
        items[1]["id"]: 1,
        items[2]["id"]: 2,
    }

    # Install the failing flush. We hold the original so we can
    # delegate the first call (so item #1's UPDATE is actually flushed
    # to the connection before we detonate on call #2).
    from sqlalchemy.ext.asyncio import AsyncSession as _AS

    original_flush = _AS.flush
    call_counter = {"n": 0}

    async def exploding_flush(self: _AS, *args: Any, **kwargs: Any) -> None:
        call_counter["n"] += 1
        if call_counter["n"] == 2:
            raise RuntimeError("injected failure mid-reorder (savepoint test)")
        await original_flush(self, *args, **kwargs)

    monkeypatch.setattr(_AS, "flush", exploding_flush)

    # We expect the RuntimeError to propagate. ``ASGITransport`` with
    # ``raise_app_exceptions=True`` (the default used by conftest)
    # re-raises the handler's unhandled exception through httpx — so
    # the ``post`` call throws rather than returning a 5xx response.
    # Either shape is fine for THIS test; what matters is that the DB
    # state is unchanged AFTER the failure. We accept both outcomes so
    # a future change to ``raise_app_exceptions`` does not break this
    # test for the wrong reason.
    try:
        reorder_response = await client.post(
            f"/api/v1/templates/{template['id']}/items/reorder",
            json={
                "items": [
                    {"id": items[0]["id"], "position_index": 2},
                    {"id": items[1]["id"], "position_index": 0},
                    {"id": items[2]["id"], "position_index": 1},
                ],
            },
        )
    except RuntimeError as exc:
        assert "injected failure mid-reorder" in str(exc)
    else:
        # If httpx did NOT re-raise, the response MUST be 5xx so the
        # test cannot silently pass against a handler that swallowed
        # the exception and returned 200.
        assert reorder_response.status_code >= 500, reorder_response.text

    # Restore the original flush so the verification queries below
    # aren't themselves affected by the patch.
    monkeypatch.setattr(_AS, "flush", original_flush)

    # Clear the session's ORM state before the verification read.
    # Two distinct problems need solving at once:
    #
    # 1. **Stale in-memory attributes.** The handler set
    #    ``item.position_index = entry.position_index`` as a plain
    #    Python attribute on ORM instances that live in the identity
    #    map. A SAVEPOINT rollback undoes the DB side but does NOT
    #    revert Python-side mutations — subsequent reads through the
    #    same session would happily return the mutated value from
    #    memory.
    #
    # 2. **Dirty state + autoflush.** The same attribute mutations
    #    also flagged those rows as dirty in the session's unit of
    #    work. With default ``autoflush=True``, any follow-up
    #    ``execute(select(...))`` would FIRST flush the pending
    #    UPDATEs, re-writing the new positions to the DB — exactly
    #    what we're trying to disprove.
    #
    # ``expunge_all`` detaches every ORM instance from the session,
    # dropping them from the identity map AND clearing the dirty
    # set. The next ``execute`` creates fresh instances from DB rows
    # inside the surviving SAVEPOINT SP1 (which, crucially, does NOT
    # hold the rolled-back SP2 UPDATEs). If the handler's SAVEPOINT
    # was missing, we would see at least one row with a mutated
    # position_index here.
    db_session.expunge_all()

    # Now read the items back via db_session and assert positions
    # are UNCHANGED from the pre-reorder state. If the SAVEPOINT had
    # not been opened, item[0]'s position would have committed as 2
    # before the RuntimeError was thrown.
    stmt = select(TemplateItem).where(
        TemplateItem.template_id == template["id"],
    )
    result = await db_session.execute(stmt)
    rows = list(result.scalars().all())
    assert len(rows) == 3
    for row in rows:
        assert row.position_index == expected_by_id[str(row.id)], (
            f"row {row.id} changed position to {row.position_index}; "
            f"expected {expected_by_id[str(row.id)]} — SAVEPOINT rollback failed"
        )
