// Typed React Query hook: GET /api/v1/me (current single-user v1 identity).
//
// This is the PATTERN TEMPLATE for Phase 2+ hooks. Notable choices:
//   - Uses the shared `api` client (openapi-fetch) — baseUrl is '/' so the
//     browser hits same-origin and `next.config.mjs` rewrites to the api
//     container. No hostname leaks to the client bundle.
//   - The query key comes from the centralized `keys` factory (D9). No raw
//     tuples outside `lib/api/queryKeys.ts`.
//   - On fetch failure, throws an Error with `normalizeApiError(body)` as the
//     message so the calling component can surface it via sonner.
//   - The response type is inferred directly from the generated schema — no
//     manual typing needed.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

// Convenience alias. If the schema ever changes the response model name, TS
// will catch it at compile time wherever this alias is consumed.
export type MeResponse = components['schemas']['MeResponse'];

export function useMe() {
  return useQuery<MeResponse>({
    queryKey: keys.me(),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/me');
      if (error || !data) {
        // `error` is typed as the matching error response body (usually
        // HTTPValidationError). If it's missing we fall back to a generic
        // message via normalizeApiError.
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
  });
}
