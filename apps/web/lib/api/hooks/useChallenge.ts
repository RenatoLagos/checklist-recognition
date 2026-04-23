// Typed React Query hook: GET /api/v1/challenges/{id}.
//
// Mirrors useTemplate verbatim — shared `api` client, tuple key from the
// centralized factory, errors coerced via normalizeApiError. 404 is
// distinguished from other failures because the detail page renders a
// dedicated <NotFound/> card in that case.
//
// We reuse the ApiError class from useTemplate so components can uniformly
// branch on HTTP status via `err instanceof ApiError && err.status === 404`.
// Keeping a single class is load-bearing: adding a parallel ChallengeApiError
// would silently shadow the branch and leak a JSON body into the UI.
//
// Enabled guard: the hook is a no-op when `id` is empty. Next's useParams()
// types the segment as `string | string[] | undefined`, so callers coerce to
// a string and the hook opts out while it's still being resolved.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { ApiError } from '@/lib/api/hooks/useTemplate';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type ChallengeRead = components['schemas']['ChallengeRead'];

export function useChallenge(id: string) {
  return useQuery<ChallengeRead>({
    queryKey: keys.challenges.detail(id),
    enabled: id.length > 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/challenges/{challenge_id}',
        { params: { path: { challenge_id: id } } },
      );
      if (error || !data) {
        throw new ApiError(normalizeApiError(error), response.status);
      }
      return data;
    },
  });
}
