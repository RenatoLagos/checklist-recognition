// Typed HTTP client for the Daymark API.
//
// One instance is created here and re-exported to the whole app. It is fully
// typed against the generated OpenAPI schema (see ./schema.ts — regenerate
// with `pnpm gen:api`).
//
// Wiring contract (ADR-015 + D6):
//   - The browser NEVER hits the api container directly. Every request goes
//     to a same-origin path under `/api/v1/*`, which `next.config.mjs`
//     rewrites server-side to `${API_URL_INTERNAL}/api/v1/*`.
//   - Therefore `baseUrl` is just "/" — same-origin relative paths. This
//     means no CORS, and the api hostname never appears in browser bundles.
//
// All method-level helpers (GET, POST, PATCH, DELETE, ...) are strongly typed:
// the path template must match a key in `paths`, and body/response types are
// inferred from the matched operation.

import createClient from 'openapi-fetch';
import type { paths } from './schema';

/**
 * The singleton fetch client. Import this from anywhere in the app that needs
 * to call the Daymark API:
 *
 *     import { api } from '@/lib/api/client';
 *     const { data, error } = await api.GET('/api/v1/templates');
 */
export const api = createClient<paths>({
  baseUrl: '/',
});

export type Api = typeof api;
