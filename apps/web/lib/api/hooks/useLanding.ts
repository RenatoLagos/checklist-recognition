// Typed React Query hook: GET /api/v1/landing.
//
// Mirrors useTemplates / useChallenges:
//   - Uses the shared `api` client (openapi-fetch); baseUrl is '/' so the
//     browser hits same-origin and Next rewrites proxy to the api container.
//   - Query key comes from the centralized factory (D9). No raw tuples.
//   - Errors coerced via normalizeApiError so sonner / surfaces render a
//     single string.
//
// Diverges from the other read hooks in one deliberate way: the response is
// parsed through `landingResponseSchema` (Zod) AFTER the openapi-fetch call.
// The Zod boundary is intentional — drift between BE and FE surfaces as a
// typed parse error in dev/test instead of a silent `undefined` in a child
// component. The hand-rolled schema is the source of truth for the
// downstream component types.
//
// Window-days parameter:
//   - `windowDays` narrows the heatmap window on the BE. The router accepts
//     `window_days` in the range [7, 730]; it defaults to 365 when the
//     parameter is omitted, so callers that don't care just pass nothing.
//   - The value is part of the query key so distinct windows are cached
//     separately.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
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
      const { data, error } = await api.GET('/api/v1/landing', {
        params: { query: { window_days: windowDays } },
      });
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return landingResponseSchema.parse(data);
    },
  });
}
