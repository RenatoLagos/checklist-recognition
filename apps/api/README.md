# daymark-api

FastAPI service for the [Checklist Recognition System](../../README.md): templates, challenges, printable pages, photo scans and progress summaries.

## Layout

- `daymark_api/routers`: HTTP endpoints under `/api/v1` (`health`, `me`, `templates`, `challenges`, `pages`, `scans`, `landing`).
- `daymark_api/scan_processor.py`: background task that reads an uploaded photo.
- `daymark_api/models`: SQLAlchemy models. See [`docs/DB_SCHEMA.md`](../../docs/DB_SCHEMA.md).
- `alembic/versions`: migrations.
- `tests`: pytest suite.

PDF rendering and photo reading live in `services/pdf_engine` and `services/scan_engine`.

## Run

The API runs in Docker as part of the Compose stack. From the repository root, after creating `.env` as described in the [root README](../../README.md#run-it-locally):

```bash
make up-build
make db-migrate
```

Interactive API docs are at http://localhost:8000/docs. The source is copied into the image, so run `make up-build` again after changing it.

## Test

With the stack running:

```bash
make test-api
```

The suite creates a temporary database on the same PostgreSQL instance and drops it afterwards. The Anthropic client is stubbed, so no API key is needed.
