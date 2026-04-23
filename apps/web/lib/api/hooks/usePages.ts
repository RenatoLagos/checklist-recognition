// Typed React Query hooks for the PageInstance resource (D10).
//
//   - usePages(challengeId)  →  GET /api/v1/challenges/{challenge_id}/pages
//   - usePage(pageId)        →  GET /api/v1/pages/{page_id}
//
// Mirrors the useTemplates / useTemplate pattern verbatim:
//   - Shared `api` client from openapi-fetch (same-origin, auto-typed).
//   - Tuple query keys from the centralized factory (`keys.pages.*`).
//   - Errors coerced via `normalizeApiError(error)` for consistent toasts.
//
// 404 handling reuses the single `ApiError` class exported from useTemplate
// so detail pages can branch on `err instanceof ApiError && err.status === 404`
// and render a dedicated <NotFound/> card (see useChallenge.ts for the
// rationale — keeping a single class prevents shadowing).
//
// The list hook is keyed on `['challenges', id, 'pages']` and the detail
// hook on `['pages', id]`. Partial-prefix invalidation of `['challenges']`
// (e.g. after a challenge delete) cascades to every nested pages list.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { ApiError } from '@/lib/api/hooks/useTemplate';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type PageInstanceRead = components['schemas']['PageInstanceRead'];

/** GET /api/v1/challenges/{challenge_id}/pages — list pages for a challenge. */
export function usePages(challengeId: string) {
  return useQuery<PageInstanceRead[]>({
    queryKey: keys.pages.list(challengeId),
    enabled: challengeId.length > 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/challenges/{challenge_id}/pages',
        { params: { path: { challenge_id: challengeId } } },
      );
      if (error || !data) {
        throw new ApiError(normalizeApiError(error), response.status);
      }
      return data;
    },
  });
}

/** GET /api/v1/pages/{page_id} — page with eager-loaded item_results. */
export function usePage(pageId: string) {
  return useQuery<PageInstanceRead>({
    queryKey: keys.pages.detail(pageId),
    enabled: pageId.length > 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/pages/{page_id}',
        { params: { path: { page_id: pageId } } },
      );
      if (error || !data) {
        throw new ApiError(normalizeApiError(error), response.status);
      }
      return data;
    },
  });
}
