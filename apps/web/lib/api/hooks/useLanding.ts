// Typed React Query hook: GET /api/v1/landing.
//
// Mirrors useTemplates / useChallenges:
//   - Uses the shared `api` client (openapi-fetch); baseUrl is '/' so the
//     browser hits same-origin and Next rewrites proxy to the api container.
//   - Query key comes from the centralized factory (D9). No raw tuples.
//   - Errors coerced via normalizeApiError so sonner / surfaces render a
//     single string.
//
// Diverges from the other read hooks in two small ways, both deliberate:
//   1. The response is parsed through `landingResponseSchema` (Zod) BEFORE
//      it lands in React Query's cache. The `lib/api/schema.ts` generated
//      types do not yet include the M10 endpoint at the time Batch 3
//      lands, so we cannot rely on the openapi-fetch generic typing here.
//      Hand-rolling the Zod schema also gives us a runtime parse boundary
//      — drift between BE and FE surfaces as a typed error in dev/test
//      instead of a silent `undefined` in a child component.
//   2. The request uses `fetch` directly (still same-origin via `/api/v1/...`)
//      because openapi-fetch keys its `paths` generic to the generated
//      schema; calling an endpoint that the schema doesn't know about
//      would force an `as any` cast. A direct fetch keeps the call
//      type-clean until the next `pnpm gen:api` run picks the endpoint up.
//
// Window-days parameter:
//   - `windowDays` narrows the heatmap window on the BE. The router
//     accepts `window_days` in the range [7, 730]; it defaults to 365
//     when the parameter is omitted, so the FE callers that don't care
//     just pass nothing.
//   - The value is part of the query key so distinct windows are cached
//     separately (e.g. a future "show 90d / 365d / 730d" toggle on the
//     heatmap would automatically refetch on toggle without code changes
//     here).

import { useQuery } from '@tanstack/react-query';

import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import {
  landingResponseSchema,
  type LandingResponse,
} from '@/lib/schemas/landing';

export type UseLandingOptions = {
  /**
   * Number of days back from today to include in the heatmap. Defaults to
   * the BE's 365 when omitted. The router clamps to [7, 730]; out-of-range
   * values come back as 422 and surface as a typed error via React Query.
   */
  windowDays?: number;
};

export function useLanding(options: UseLandingOptions = {}) {
  const { windowDays } = options;

  return useQuery<LandingResponse>({
    queryKey: keys.landing.detail(windowDays),
    queryFn: async () => {
      const url =
        windowDays === undefined
          ? '/api/v1/landing'
          : `/api/v1/landing?window_days=${encodeURIComponent(windowDays)}`;

      const response = await fetch(url, {
        method: 'GET',
        headers: { Accept: 'application/json' },
      });

      if (!response.ok) {
        // Match the other hooks: try to parse a FastAPI-style error body and
        // throw a plain Error with a single human-readable message. If the
        // body isn't JSON (e.g. a Next.js HTML 502 page), fall back to a
        // status-line message rather than crashing on JSON.parse.
        let errorBody: unknown = undefined;
        try {
          errorBody = await response.json();
        } catch {
          errorBody = undefined;
        }
        throw new Error(
          normalizeApiError(errorBody) ||
            `Landing request failed: ${response.status} ${response.statusText}`,
        );
      }

      const json: unknown = await response.json();
      // Zod parse is the runtime boundary that the generated TS types don't
      // give us until the OpenAPI schema is regenerated. A drift bug shows
      // up as a parse error in tests/dev rather than a silent `undefined`.
      return landingResponseSchema.parse(json);
    },
  });
}
