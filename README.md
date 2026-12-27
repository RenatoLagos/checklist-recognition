# Checklist Recognition System

Print a checklist, tick it by hand, photograph the page, and get every checkbox back as structured data.

## What it does

- Builds habit checklist templates in a web app, with per-item weekday rules and three print styles.
- Generates dated, printable PDF pages for a multi-day challenge, each with its own QR code.
- Reads a phone photo of a filled page: the QR identifies the page, a vision model reads the checkboxes.
- Offers a review step where results can be corrected before they are saved.
- Summarizes progress with streaks and an activity heatmap.

## How it works

```
photo -> POST /api/v1/scans -> 202 + scan_id -> background task -> QR -> vision model -> confirm -> saved
                               web app polls GET /api/v1/scans/{id}
```

| Decision | Why | Code |
|----------|-----|------|
| The upload returns `202` and classification runs in a FastAPI `BackgroundTask` | The upload request does not wait for the model. A job queue was not justified for a single user. | [`routers/scans.py`](apps/api/daymark_api/routers/scans.py), [`scan_processor.py`](apps/api/daymark_api/scan_processor.py) |
| The model must answer through a forced tool call | The result arrives as a structured object, so there is no free text to parse. Out-of-range item indexes are discarded. | [`vlm.py`](services/scan_engine/daymark_scan_engine/vlm.py) |
| A vision model replaced the OpenCV/Otsu classifier | Thresholding misclassified real photos: uneven light, bleeding ink, irregular marks. | [`vlm.py`](services/scan_engine/daymark_scan_engine/vlm.py) |
| No fallback to the old classifier | If the model call fails, the scan is `failed` with `vlm_unavailable`. A visible error is better than a silent wrong answer. | [`scan_processor.py`](apps/api/daymark_api/scan_processor.py) |
| A decoded QR is not trusted on its own | The page must belong to the user who uploaded the photo; otherwise the scan fails with `qr_unknown_page`. | [`scan_processor.py`](apps/api/daymark_api/scan_processor.py) |
| Uploads are limited and normalized | Over 15 MB returns `413`; anything but JPEG or PNG returns `415`. Accepted images are re-encoded to JPEG (longest edge at most 2000 px), and file paths are derived from the scan ID. | [`routers/scans.py`](apps/api/daymark_api/routers/scans.py) |
| Confidence gates the review step | Quick Scan confirms automatically only if every item reports at least 0.85 confidence, as estimated by the model itself. | [`scanConfidence.ts`](apps/web/lib/scanConfidence.ts) |

Repository layout:

- `apps/web`: Next.js app.
- `apps/api`: FastAPI service, SQLAlchemy models, Alembic migrations.
- `services/pdf_engine`: Jinja2 and WeasyPrint rendering, QR encoding.
- `services/scan_engine`: QR decoding, page alignment, checkbox classification.
- `infra/docker`: Dockerfiles and Compose stack.
- [`docs/DB_SCHEMA.md`](docs/DB_SCHEMA.md): database schema.

## Stack

- **Web:** Next.js 15, React 19, TypeScript, Tailwind 4, TanStack Query, React Hook Form, Zod.
- **API:** Python 3.12, FastAPI, async SQLAlchemy 2, Alembic, PostgreSQL 16.
- **Documents and vision:** WeasyPrint, qrcode, pyzbar, OpenCV, Pillow, Claude Haiku 4.5.
- **Infrastructure:** Docker Compose, pnpm workspaces.

## Run it locally

You need Docker with Compose, Make, and an Anthropic API key to process scans.

```bash
cp .env.example .env
# In .env: set DAYMARK_USER_EMAIL and add ANTHROPIC_API_KEY=<your key>
make up-build     # build and start db, api and web
make db-migrate   # apply migrations, then restart the api
```

- Web app: http://localhost:3000
- API docs: http://localhost:8000/docs
- `make down` stops the stack **and deletes the database volume**.

## Tests

The tests replace the Anthropic client with stubs, so no API key is needed.

**PDF and scan engines** need Python 3.12 and the system libraries for WeasyPrint and ZBar (listed in [`api.Dockerfile`](infra/docker/api.Dockerfile)):

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e "services/pdf_engine[dev]" -e "services/scan_engine[dev]"
(cd services/pdf_engine && pytest)
(cd services/scan_engine && pytest)
```

**API** tests run against PostgreSQL inside the running stack:

```bash
make test-api
```

**Web** needs Node 20.11 or later and pnpm 9:

```bash
pnpm install
pnpm --filter @daymark/web lint
pnpm --filter @daymark/web typecheck
pnpm --filter @daymark/web test
```

**Browser test** (Playwright, needs the running stack):

```bash
pnpm --filter @daymark/web exec playwright install chromium
pnpm --filter @daymark/web e2e
```

## Status and limits

A personal prototype, built April to May 2026. It is not hardened for deployment.

- **Single user, no authentication.** The API resolves every request to one seeded user. The schema carries `user_id` for a later multi-user version.
- **Restarts lose work.** A server restart leaves in-flight scans in `pending` or `processing`. The fix is a real worker plus a job that reaps stale rows.
- **Classification blocks the API.** The background task calls the synchronous SDK client on the event loop, so other requests wait while a scan is classified.
- **Low-confidence Quick Scans need a second upload.** The redirect to the review screen does not yet carry the finished scan over.
- **Photos leave the machine.** Each scanned page is sent to the Anthropic API.
- **The UI mixes English and Spanish.**

Built by Renato Lagos: [portfolio](https://porfolio-renatolagos-projects.vercel.app) and [LinkedIn](https://www.linkedin.com/in/renato-lagos/).
