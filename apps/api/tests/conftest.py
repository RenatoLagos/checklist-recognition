"""Shared pytest fixtures for the Daymark API test suite.

Test isolation strategy (ADR-007 / ADR-008 in the change's design doc):

* **Per-run disposable database.** A session-scoped autouse fixture creates
  a fresh ``daymark_test_<nonce>`` database on the same Postgres instance
  the dev stack uses, runs ``alembic upgrade head`` against it, and drops
  it at the end of the run. The migration we actually ship is the one
  under test — no parallel ``create_all()`` path can drift from it.
* **Per-test SAVEPOINT rollback.** Each test receives a ``db_session``
  wrapped in a nested transaction (SAVEPOINT). Whatever the test writes,
  reads, or triggers is rolled back before the next test runs, so tests
  never see each other's state and no row ever survives the suite.
* **Real FastAPI lifespan.** The ``client`` fixture wraps the app with
  ``asgi_lifespan.LifespanManager`` so the seed hook runs against the
  disposable DB — without it, ``ASGITransport`` silently skips the
  ``lifespan`` scope and seed-dependent tests would be green for the
  wrong reason.

Guardrail: the test-DB name MUST NOT equal ``daymark`` (the dev database).
The session-scoped setup fails fast if that invariant is ever violated —
no catastrophic wipe of the developer's working DB.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from daymark_api.core.config import get_settings
from daymark_api.core.db import get_session
from daymark_api.main import app as _fastapi_app
from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User

_DEV_DB_NAME = "daymark"
_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _swap_db_name(async_dsn: str, new_db: str) -> str:
    """Return ``async_dsn`` with the database name replaced by ``new_db``.

    Used both to derive the disposable test DB URL (``daymark`` ->
    ``daymark_test_<nonce>``) and the maintenance URL used to issue
    ``CREATE DATABASE`` / ``DROP DATABASE`` (``daymark`` -> ``postgres``).
    """

    parts = urlsplit(async_dsn)
    new_path = f"/{new_db}"
    return urlunsplit(parts._replace(path=new_path))


def _to_asyncpg_dsn(async_dsn: str) -> str:
    """Strip the SQLAlchemy ``+asyncpg`` suffix so raw asyncpg accepts it."""

    return async_dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest.fixture(scope="session")
def event_loop() -> Iterator[asyncio.AbstractEventLoop]:
    """Single event loop for the whole test session.

    pytest-asyncio's default ``function`` scope would spin a fresh loop per
    test, which is incompatible with session-scoped async fixtures (the
    engine bound to the test DB outlives any one test). A single session
    loop keeps everything on the same asyncio runtime.
    """

    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Return the DSN of the disposable test database.

    Derives from ``DATABASE_URL`` (the same env var the app reads) by
    swapping in ``daymark_test_<nonce>``. The nonce keeps parallel test
    runs from stepping on each other and guarantees no leftover database
    from a previous failed run gets reused silently.
    """

    base = get_settings().database_url
    nonce = secrets.token_hex(4)
    test_db = f"daymark_test_{nonce}"
    if test_db == _DEV_DB_NAME:
        raise pytest.UsageError(
            f"Refusing to run tests against the dev database {_DEV_DB_NAME!r}. "
            "Check the disposable-DB nonce generation in conftest.py.",
        )
    return _swap_db_name(base, test_db)


@pytest.fixture(scope="session", autouse=True)
async def _created_test_database(test_database_url: str) -> AsyncIterator[None]:
    """Create the disposable test DB, migrate it, drop it at session end.

    Steps:

    1. Connect to the maintenance ``postgres`` DB via raw asyncpg —
       ``CREATE DATABASE`` cannot run inside a transaction, and
       SQLAlchemy's async engine always wraps statements in one.
    2. ``CREATE DATABASE daymark_test_<nonce>``.
    3. Repoint ``DATABASE_URL`` in the process env to the test DB, clear
       the cached :class:`Settings`, and run ``alembic upgrade head``
       programmatically. env.py reads Settings, so the migration targets
       the disposable DB without any CLI fiddling.
    4. Yield — the test run happens here.
    5. Restore the original ``DATABASE_URL`` and ``DROP DATABASE`` with
       ``WITH (FORCE)`` so lingering idle connections don't block the drop.
    """

    original_dsn = os.environ["DATABASE_URL"]
    maintenance_dsn = _to_asyncpg_dsn(_swap_db_name(original_dsn, "postgres"))
    test_db_name = urlsplit(test_database_url).path.lstrip("/")
    if test_db_name == _DEV_DB_NAME:
        raise pytest.UsageError(
            f"Test DB name resolved to {_DEV_DB_NAME!r} — aborting to protect "
            "the dev database.",
        )

    conn = await asyncpg.connect(maintenance_dsn)
    try:
        await conn.execute(f'CREATE DATABASE "{test_db_name}"')
    finally:
        await conn.close()

    # Run the real Alembic migration pipeline. env.py pulls the DSN from
    # Settings, so we swap the env var + clear the cache for the duration
    # of the migration and restore it after.
    #
    # Alembic is invoked via ``asyncio.to_thread`` because env.py wraps its
    # async work in ``asyncio.run(...)``. Calling that directly from this
    # async fixture would raise ``RuntimeError: asyncio.run() cannot be
    # called from a running event loop``. Running it in a worker thread
    # gives env.py its own fresh loop.
    os.environ["DATABASE_URL"] = test_database_url
    get_settings.cache_clear()
    try:
        cfg = AlembicConfig(str(_ALEMBIC_INI))
        await asyncio.to_thread(alembic_command.upgrade, cfg, "head")
    finally:
        # Leave DATABASE_URL pointed at the test DB for the duration of
        # the session so the app's own engine (imported in main.py) hits
        # the test DB too. We'll restore it in the teardown block.
        pass

    try:
        yield
    finally:
        os.environ["DATABASE_URL"] = original_dsn
        get_settings.cache_clear()

        conn = await asyncpg.connect(maintenance_dsn)
        try:
            # FORCE is Postgres 13+; the stack runs 16 so it's safe.
            await conn.execute(f'DROP DATABASE IF EXISTS "{test_db_name}" WITH (FORCE)')
        finally:
            await conn.close()


@pytest.fixture(scope="session")
async def async_engine(
    _created_test_database: None,
    test_database_url: str,
) -> AsyncIterator[AsyncEngine]:
    """Session-scoped async engine bound to the migrated test DB.

    ``NullPool`` because the test suite opens and closes connections on
    demand (per-test SAVEPOINT pattern) — a pooled engine would hold
    idle connections open past the test lifetime and occasionally block
    the DROP DATABASE at the end of the session.
    """

    engine = create_async_engine(test_database_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def async_session_factory(
    async_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Factory producing :class:`AsyncSession` bound to the test engine."""

    return async_sessionmaker(
        bind=async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@pytest.fixture(scope="session", autouse=True)
def _rebind_app_engine_to_test_db(
    async_engine: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> Iterator[None]:
    """Point the app's module-level engine/sessionmaker at the test DB.

    ``daymark_api.core.db`` creates ``engine`` and ``AsyncSessionLocal`` at
    module import time, reading ``DATABASE_URL`` once. By the time the
    ``_created_test_database`` fixture swaps ``DATABASE_URL`` to the test DSN,
    those objects are already bound to the dev DB — so the lifespan seed
    would silently INSERT into the dev DB, not the disposable test DB, and
    tests asserting via ``db_session`` would see zero rows.

    Rebind both the ``daymark_api.core.db`` module globals AND the names
    ``daymark_api.main`` captured at its own import (``from ...db import
    AsyncSessionLocal, engine``) so the lifespan actually uses the test engine.

    Restore on session teardown in case pytest reuses the process for
    subsequent invocations.
    """

    import daymark_api.core.db as _db_module
    import daymark_api.main as _main_module

    original = (
        _db_module.engine,
        _db_module.AsyncSessionLocal,
        _main_module.engine,
        _main_module.AsyncSessionLocal,
    )

    _db_module.engine = async_engine
    _db_module.AsyncSessionLocal = async_session_factory
    _main_module.engine = async_engine
    _main_module.AsyncSessionLocal = async_session_factory

    try:
        yield
    finally:
        (
            _db_module.engine,
            _db_module.AsyncSessionLocal,
            _main_module.engine,
            _main_module.AsyncSessionLocal,
        ) = original


@pytest.fixture
async def db_session(async_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Yield a per-test :class:`AsyncSession` wrapped in a SAVEPOINT.

    Implements SQLAlchemy's "Joining a Session into an External Transaction"
    recipe for async: open a connection, begin a top-level transaction,
    begin a nested SAVEPOINT, and bind the session to that connection.
    An ``after_transaction_end`` listener re-opens a SAVEPOINT whenever
    the inner one completes (e.g. the test code called ``session.commit()``
    — which commits the savepoint, not the outer transaction). Without
    this listener a second commit in the same test would bleed into the
    outer transaction and the rollback on teardown would be a no-op.

    On teardown we roll back the outer transaction, which discards every
    SAVEPOINT opened inside it — the test DB is pristine for the next
    test regardless of what the test did (commit, rollback, implicit flush).
    """

    async with async_engine.connect() as connection:
        trans = await connection.begin()
        await connection.begin_nested()

        session = AsyncSession(bind=connection, expire_on_commit=False)

        @event.listens_for(session.sync_session, "after_transaction_end")
        def _restart_savepoint(sync_session: object, transaction: object) -> None:
            # Re-open a SAVEPOINT whenever the inner one ends so that any
            # subsequent session.commit() inside the test stays isolated.
            if (
                transaction.nested  # type: ignore[attr-defined]
                and not transaction._parent.nested  # type: ignore[attr-defined]
            ):
                connection.sync_connection.begin_nested()  # type: ignore[union-attr]

        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()


@pytest.fixture
def app_with_db(db_session: AsyncSession) -> Iterator[object]:
    """Yield the FastAPI app with ``get_session`` overridden to share the savepoint.

    Every request routed through this app will see the **same** savepoint-
    wrapped session the test is using, so reads in the app and asserts in
    the test observe identical data without fighting over transaction
    boundaries.
    """

    async def _override_get_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    _fastapi_app.dependency_overrides[get_session] = _override_get_session
    try:
        yield _fastapi_app
    finally:
        _fastapi_app.dependency_overrides.pop(get_session, None)


@pytest.fixture
async def client(app_with_db: object) -> AsyncIterator[AsyncClient]:
    """Yield an ``httpx.AsyncClient`` with lifespan actually fired.

    ``ASGITransport`` alone would skip the ``lifespan`` scope — our seed
    hook would never run and the ``GET /api/v1/me`` tests would fail for
    the wrong reason. Wrapping the app in ``LifespanManager`` dispatches
    startup/shutdown against the disposable test DB so the full boot path
    is exercised end-to-end.
    """

    async with LifespanManager(app_with_db) as lifespan_app:  # type: ignore[arg-type]
        transport = ASGITransport(app=lifespan_app.app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as http_client:
            yield http_client


# ---------------------------------------------------------------------------
# Multi-user fixtures (Phase 5)
#
# The M2 router enforces user-scoping at every handler via
# ``user_scoped_select``. To prove the guardrail holds in every direction
# we need a second ``User`` plus factory helpers that insert owned rows
# without running them through the API (the API is authed as the seeded
# user; inserting "other user" rows via the API would be impossible by
# definition). All fixtures below share the per-test savepoint-wrapped
# ``db_session``, so any row they create is rolled back at teardown —
# tests never see each other's state, the same contract the seeded
# ``client`` fixture honors for API-created rows.
#
# Why ``flush()`` (not ``commit()``)?
# ``db_session`` runs inside a SAVEPOINT; ``commit()`` on the session
# releases the inner savepoint (and the conftest's
# ``after_transaction_end`` listener re-opens one), so both approaches
# eventually roll back on teardown. We use ``flush()`` for the
# factory helpers because that's the minimum needed to assign
# server-default columns (``id``, ``created_at``, ``updated_at``) to the
# in-memory ORM instance, and it avoids an extra round-trip through the
# savepoint restart machinery. The existing inline "other-user" blocks
# in ``test_templates_crud.py`` etc. use ``commit()`` for historical
# reasons — both work, but ``flush()`` is cheaper.
# ---------------------------------------------------------------------------


@pytest.fixture
async def other_user(db_session: AsyncSession) -> User:
    """Insert a second :class:`User` row distinct from the seeded user.

    Used by the cross-user guardrail tests: the API always authenticates
    as the seeded user (email = ``settings.daymark_user_email``), so to
    prove that a row owned by someone else returns 404 we need a second
    user row that is **not** the seed.

    Scope is function (per-test) so the row lives inside the savepoint
    opened by :func:`db_session` and is rolled back on teardown — no
    cross-test bleed even if two tests grab this fixture with the same
    email.

    The chosen email (``other@example.com``) is deliberately NOT
    ``DAYMARK_USER_EMAIL`` — ``get_current_user`` looks up by the settings
    email, so an ``other@`` row is invisible to the auth dependency and
    any template / challenge attached to it is by construction foreign.
    """

    user = User(email="other@example.com", display_name="other")
    db_session.add(user)
    await db_session.flush()
    return user


@pytest.fixture
async def make_template(
    db_session: AsyncSession,
) -> Callable[..., Awaitable[Template]]:
    """Return an async factory that creates :class:`Template` rows owned by a user.

    Usage::

        tpl = await make_template(other_user)
        tpl_b = await make_template(other_user, name="custom", paper_size="Letter")

    Defaults mirror the ORM / DB defaults for anything the test does not
    care about, so callers only need to override the fields that matter
    to the assertion they're about to make. Rows are inserted via
    ``session.add + flush`` so server-assigned columns (``id``,
    ``created_at``, ``updated_at``) are populated before the caller uses
    them; the outer savepoint is still the one owned by
    :func:`db_session`, so teardown rolls everything back.

    Factory signature::

        async def _make(user: User, **overrides) -> Template: ...

    Parameters:
        user: The :class:`User` the template should belong to. Typically
            :fixture:`other_user` in cross-user guardrail tests.
        **overrides: Any :class:`Template` column name (e.g. ``name``,
            ``paper_size``, ``is_active``) to override the default.
    """

    async def _make(user: User, **overrides: object) -> Template:
        defaults: dict[str, object] = {
            "name": "Test Template",
            "title": "Test",
            "paper_size": "A4",
            "language": "es",
            "version": 1,
            "layout_config": {},
            "is_active": True,
        }
        defaults.update(overrides)
        template = Template(user_id=user.id, **defaults)
        db_session.add(template)
        await db_session.flush()
        return template

    return _make


@pytest.fixture
async def make_challenge(
    db_session: AsyncSession,
) -> Callable[..., Awaitable[Challenge]]:
    """Return an async factory that creates :class:`Challenge` rows owned by a user.

    Usage::

        ch = await make_challenge(other_user)
        ch_b = await make_challenge(other_user, total_days=60, status="completed")

    Defaults are sensible for the "fresh active challenge" case — the
    common shape across M2 challenge tests. Callers override whatever
    they need via kwargs. Insertion goes through ``session.add + flush``
    against the savepoint-scoped :func:`db_session`, so rows disappear at
    teardown with everything else.

    Factory signature::

        async def _make(user: User, **overrides) -> Challenge: ...

    Parameters:
        user: The :class:`User` the challenge should belong to.
        **overrides: Any :class:`Challenge` column name (``name``,
            ``total_days``, ``start_date``, ``status``, etc.) to override
            the default.
    """

    async def _make(user: User, **overrides: object) -> Challenge:
        defaults: dict[str, object] = {
            "name": "Test Challenge",
            "total_days": 30,
            "start_date": date.today(),
            "status": "active",
        }
        defaults.update(overrides)
        challenge = Challenge(user_id=user.id, **defaults)
        db_session.add(challenge)
        await db_session.flush()
        return challenge

    return _make


@pytest.fixture
async def make_template_item(
    db_session: AsyncSession,
) -> Callable[..., Awaitable[TemplateItem]]:
    """Return an async factory that creates :class:`TemplateItem` rows on a template.

    Usage::

        item = await make_template_item(some_template)
        item_b = await make_template_item(
            some_template,
            label="custom",
            position_index=3,
            type="text",
        )

    Unlike the template / challenge factories, this one takes a
    :class:`Template` (not a :class:`User`) because items belong to
    templates via ``template_id`` — the owning user is transitively
    determined by the parent's ``user_id``. The factory is especially
    useful for cross-user tests that need to seed a row under another
    user's template to probe the guardrail.

    Defaults mirror the DB defaults for columns the caller does not
    override. Insertion goes through ``session.add + flush`` against the
    savepoint-scoped :func:`db_session`.

    Factory signature::

        async def _make(template: Template, **overrides) -> TemplateItem: ...

    Parameters:
        template: The :class:`Template` the item should belong to.
        **overrides: Any :class:`TemplateItem` column name
            (``label``, ``type``, ``position_index``, ``roi_config``,
            ``is_required``, ``is_active``) to override the default.
    """

    async def _make(template: Template, **overrides: object) -> TemplateItem:
        defaults: dict[str, object] = {
            "label": "Item",
            "type": "checkbox",
            "position_index": 0,
            "roi_config": {},
            "is_required": False,
            "is_active": True,
        }
        defaults.update(overrides)
        item = TemplateItem(template_id=template.id, **defaults)
        db_session.add(item)
        await db_session.flush()
        return item

    return _make


# ---------------------------------------------------------------------------
# M4 factories (PageInstance, ItemResult)
#
# Same savepoint-scoped pattern as the earlier factories. PageInstances
# belong to a (template, challenge) pair and snapshot ``template_version``
# at insert time — the ``make_page_instance`` factory signature takes the
# template + challenge explicitly so cross-user tests can mix and match
# without pulling the router's template-ownership rule into the fixture.
# ---------------------------------------------------------------------------


@pytest.fixture
async def make_page_instance(
    db_session: AsyncSession,
) -> Callable[..., Awaitable[PageInstance]]:
    """Return an async factory that creates :class:`PageInstance` rows.

    Usage::

        page = await make_page_instance(template=tpl, challenge=ch)
        page_day2 = await make_page_instance(
            template=tpl,
            challenge=ch,
            challenge_day=2,
            iso_date=date(2026, 1, 2),
        )

    Defaults mirror "first day of the challenge" — ``challenge_day=1``,
    ``iso_date=date.today()``, ``display_date="Day 1"``. Callers
    override whatever they need via kwargs. ``template_version`` is
    snapshotted from ``template.version`` automatically (matching the
    router behavior) unless explicitly overridden. ``pdf_file_path``
    and ``qr_payload`` default to ``None`` per M4 proposal NG1/NG2.

    Rows go through ``session.add + flush`` so server-assigned
    columns (``id``, ``created_at``) are populated before the caller
    uses them; the outer savepoint owned by :func:`db_session` rolls
    everything back on teardown.
    """

    async def _make(
        template: Template,
        challenge: Challenge,
        **overrides: object,
    ) -> PageInstance:
        defaults: dict[str, object] = {
            "template_version": template.version,
            "challenge_day": 1,
            "challenge_total": challenge.total_days,
            "display_date": "Day 1",
            "iso_date": date.today(),
            "pdf_file_path": None,
            "qr_payload": None,
        }
        defaults.update(overrides)
        page = PageInstance(
            template_id=template.id,
            challenge_id=challenge.id,
            **defaults,
        )
        db_session.add(page)
        await db_session.flush()
        return page

    return _make


@pytest.fixture
async def make_item_result(
    db_session: AsyncSession,
) -> Callable[..., Awaitable[ItemResult]]:
    """Return an async factory that creates :class:`ItemResult` rows.

    Usage::

        result = await make_item_result(page=page, item=checkbox_item, value=True)
        result2 = await make_item_result(
            page=page,
            item=text_item,
            value="ok",
            source="manual",
        )

    The factory routes ``value`` to the correct column
    (``value_bool`` / ``value_text`` / ``value_number``) based on
    ``item.type``. This mirrors the router's dispatch so tests can
    seed item_results in the same shape the API would produce — a
    second factory that exposes the raw columns would invite a
    divergence where fixture data does not match wire-layer
    behavior.

    Defaults: ``source='manual'`` (M4's only supported source per
    proposal NG3) and ``corrected_manually=False``.
    """

    async def _make(
        page: PageInstance,
        item: TemplateItem,
        value: object,
        **overrides: object,
    ) -> ItemResult:
        value_bool: bool | None = None
        value_text: str | None = None
        value_number: Decimal | None = None
        if item.type == "checkbox":
            value_bool = bool(value)
        elif item.type == "text":
            value_text = value  # type: ignore[assignment]
        elif item.type == "number":
            value_number = Decimal(str(value))
        else:  # pragma: no cover — item CHECK constraint prevents this
            raise ValueError(f"Unsupported item.type={item.type!r} in fixture")

        defaults: dict[str, object | None] = {
            "value_bool": value_bool,
            "value_text": value_text,
            "value_number": value_number,
            "source": "manual",
            "corrected_manually": False,
        }
        defaults.update(overrides)
        result = ItemResult(
            page_instance_id=page.id,
            template_item_id=item.id,
            **defaults,
        )
        db_session.add(result)
        await db_session.flush()
        return result

    return _make
