# @daymark/web

Next.js 15 and React 19 frontend for the [Checklist Recognition System](../../README.md): edit templates, manage challenges, print pages, upload photos and review the results.

## Layout

- `app`: routes (`/`, `/habits`, `/challenges`, `/scan`).
- `components`: UI, grouped by feature.
- `lib/api`: typed API client and TanStack Query hooks. `schema.ts` is generated from the API's OpenAPI document.

The browser only calls `/api/v1/*` on the web origin. Next.js forwards those requests to `API_URL_INTERNAL` (default `http://localhost:8000`).

## Run

The full stack starts as described in the [root README](../../README.md#run-it-locally). To run only the web app on the host against an API on port 8000, stop the `web` container so port 3000 is free, then from the repository root:

```bash
pnpm install
pnpm --filter @daymark/web dev
```

To regenerate the API types while the API is running:

```bash
pnpm --filter @daymark/web gen:api
```

## Test

From the repository root:

```bash
pnpm --filter @daymark/web lint
pnpm --filter @daymark/web typecheck
pnpm --filter @daymark/web test
```

The Playwright test needs the running stack:

```bash
pnpm --filter @daymark/web exec playwright install chromium
pnpm --filter @daymark/web e2e
```
