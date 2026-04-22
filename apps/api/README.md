# daymark-api

FastAPI backend for Daymark, the printable habit tracker.

## Overview

- **Framework**: FastAPI 0.115.x on Python 3.12
- **Server**: Uvicorn (standard extras)
- **Validation**: Pydantic v2 + pydantic-settings
- **Tests**: pytest + pytest-asyncio + httpx `AsyncClient` (ASGI transport, no sockets)
- **Package manager**: [uv](https://docs.astral.sh/uv/) — this package owns its
  own `pyproject.toml`; there is no root Python workspace.

All routes are mounted under the `/api/v1` prefix. Milestone 0 ships only the
health endpoint; business endpoints (templates, challenges, scans, auth) land
in later milestones.

## Layout

```
apps/api/
├── pyproject.toml          # uv-managed, hatchling build backend
├── README.md               # this file
├── daymark_api/
│   ├── __init__.py
│   └── main.py             # FastAPI app + v1 router
└── tests/
    ├── __init__.py
    ├── conftest.py         # async httpx client fixture
    └── test_health.py      # GET /api/v1/health contract test
```

## Quickstart

From `apps/api/`:

```bash
# Install deps (creates .venv/ automatically)
uv sync --extra dev

# Run the dev server with autoreload
uv run uvicorn daymark_api.main:app --reload --host 0.0.0.0 --port 8000

# Run the test suite
uv run pytest
```

The server will be reachable at <http://localhost:8000>; the OpenAPI docs are
at <http://localhost:8000/docs>.

## Endpoints

| Method | Path              | Description                      |
| ------ | ----------------- | -------------------------------- |
| GET    | `/api/v1/health`  | Liveness probe → `{"status":"ok"}` |

The health endpoint is dependency-free (no DB, no external calls) so it
remains green while downstream services are still booting. It is the contract
the `api` container's Docker healthcheck polls.

## Development notes

- **Async-first**: all request handlers SHOULD be `async def`; blocking work
  belongs in a worker or thread pool, never in a handler.
- **No root `__init__.py` side effects**: import-time code must stay free of
  DB connections, file I/O, or network calls so tests and CLI tools import
  cheaply.
- **Versioned routes**: every new router is mounted under `/api/v1`. New
  versions (`/api/v2`) are additive — old versions are deprecated, not
  deleted, until clients migrate.

### DB workflow

Boot flow:

```
make up            # starts db + api + web, waits for healthchecks
                   # the API's FastAPI lifespan seeds exactly one user row
                   # (from DAYMARK_USER_EMAIL) on first boot — idempotent,
                   # so later boots are no-ops.
```

Day-to-day:

| Task                                  | Command                              |
| ------------------------------------- | ------------------------------------ |
| Start fresh (wipes the DB volume)     | `make db-reset`                      |
| Run the test suite in the container   | `make test-api`                      |
| Apply pending migrations              | `make db-migrate`                    |
| Create a new migration                | `make db-revision MSG="add foo"`     |
| Roll back one migration               | `make db-downgrade`                  |
| Open a `psql` shell on the dev DB     | `make psql`                          |
| Bash into the API container           | `make shell-api`                     |

Tests run against a **disposable** database (`daymark_test_<nonce>`)
created per run on the same Postgres instance — the dev DB is never
touched. Each test is wrapped in a SAVEPOINT and rolled back on
teardown, so the suite is isolated even though every test hits a real
Postgres. See `tests/conftest.py` for the full setup.

Creating a new migration:

1. Edit the ORM models in `daymark_api/models/`.
2. Register any new models in `daymark_api/models/__init__.py` (Alembic
   autogenerate only sees what's imported there).
3. `make db-revision MSG="short description"` drops a new file in
   `alembic/versions/`. Review it — autogenerate catches most things,
   but triggers, data migrations, and server-side defaults often need
   hand-editing.
4. `make db-migrate` to apply it, then `make test-api` to verify.
