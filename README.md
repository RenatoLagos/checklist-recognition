# Daymark

Printable habit tracker, hybrid paper + software. You design a checklist template
from the web, generate a PDF with a unique QR per page, print it, fill it in by hand,
scan it back, and the system extracts the results locally (QR + checkboxes + OCR)
into an auditable database.

This repo is the **monorepo root** for all of Daymark: web app, API, scan/PDF/QR
services, shared packages, infra, and docs.

---

## Monorepo Map

```
apps/
  web/            Next.js 15 + React 19 frontend (App Router)
  api/            FastAPI + SQLAlchemy 2 backend
services/
  pdf_engine/     WeasyPrint + Jinja2 — HTML/CSS is the single source of truth
  qr_engine/      qrcode[pil] encode, pyzbar (ZBar) decode
  scan_engine/    OpenCV 4 + Pillow + PaddleOCR — 9-stage scan pipeline
  analytics/      Aggregations and reports
packages/         Shared TS packages (types, UI primitives) — wired via pnpm workspaces
infra/
  docker/         docker-compose.yml + Dockerfiles for web / api / db
data/             Runtime artifacts (uploads, scans, generated PDFs) — gitignored
docs/             Architecture notes, ADRs, runbooks
```

## Quickstart

```bash
cp .env.example .env
docker compose -f infra/docker/docker-compose.yml up --wait
```

When `--wait` returns cleanly, all three containers (`db`, `api`, `web`) are healthy:

- Web:  http://localhost:3000
- API:  http://localhost:8000  (OpenAPI docs at `/docs`)
- DB:   postgres on `localhost:5432` (inside the compose network: `db:5432`)

## Tech Stack

- **Frontend**: Next.js 15, React 19, TypeScript 5, Tailwind 4, shadcn/ui,
  React Query, Zustand, React Hook Form + Zod, dnd-kit, Vitest, Playwright.
- **Backend**: FastAPI, Python 3.12, SQLAlchemy 2 (async), Alembic, Pydantic v2,
  pytest, httpx AsyncClient.
- **Database**: PostgreSQL 16, UUID v7 PKs, JSONB for layout/ROI/QR payloads.
- **Services** (Python): WeasyPrint (PDF), qrcode / pyzbar (QR), OpenCV +
  PaddleOCR (scan pipeline).
- **Infra**: Docker Compose, GitHub Actions CI (lint + test + build).

## Repo Conventions

- Package manager: **pnpm** (pinned via `packageManager` in root `package.json`).
- Python packages are **isolated**: each app/service owns its own `pyproject.toml`;
  there is no root Python workspace (see `docs/adr/` once populated).
- Commits follow **Conventional Commits** (`feat:`, `fix:`, `chore:`, `docs:` ...).
- Branch: `main` (trunk-based; feature branches merge via PR).

## Status

Milestone 0 — **scaffolding only**. Real business logic lands in later milestones:

1. M0 — Monorepo scaffold + `docker compose up --wait` works (this milestone).
2. M1 — DB schema + migrations.
3. M2 — Template designer (web).
4. M3 — PDF + QR generation.
5. M4 — Scan ingest + OCR pipeline.
6. M5 — Review gate + analytics.

---

Single-user for v1 (owner: the primary user); schema is multi-user ready for v2.
