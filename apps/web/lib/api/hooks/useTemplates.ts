// Typed React Query hook: GET /api/v1/templates.
//
// Follows the useMe pattern template verbatim:
//   - Uses the shared `api` client (openapi-fetch); baseUrl is '/' so the
//     browser hits same-origin and Next rewrites proxy to the api container.
//   - Query key comes from the centralized factory (D9). No raw tuples.
//   - Errors coerced via normalizeApiError so sonner renders a single string.
//   - Response type inferred directly from the generated schema (no `any`).

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type TemplateRead = components['schemas']['TemplateRead'];

export function useTemplates() {
  return useQuery<TemplateRead[]>({
    queryKey: keys.templates.list(),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/templates');
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
  });
}
