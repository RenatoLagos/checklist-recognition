// Typed React Query hook: GET /api/v1/templates/{id}.
//
// Mirrors the useMe / useTemplates pattern template:
//   - Shared `api` client (openapi-fetch), same-origin '/' baseUrl.
//   - Query key from the centralized factory (keys.templates.detail(id)).
//   - Errors coerced via normalizeApiError(error) so toasts stay consistent.
//
// 404 handling (per Phase 3 design, observation #289):
//   We distinguish "not found" from other failures because the page renders a
//   dedicated <NotFound/> card rather than a destructive Alert in that case.
//   openapi-fetch returns the raw Response on the result envelope, so we
//   attach `status` to the Error instance as a property the page can check.
//
// Enabled guard: the hook is a no-op when `id` is empty. Next's useParams()
// types the segment as `string | string[] | undefined`, so callers pass a
// coerced string and the hook opts out while it's still being resolved.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type TemplateRead = components['schemas']['TemplateRead'];

/** Error subclass that carries the HTTP status code through to components. */
export class ApiError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export function useTemplate(id: string) {
  return useQuery<TemplateRead>({
    queryKey: keys.templates.detail(id),
    enabled: id.length > 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/templates/{template_id}',
        { params: { path: { template_id: id } } },
      );
      if (error || !data) {
        throw new ApiError(normalizeApiError(error), response.status);
      }
      return data;
    },
  });
}
