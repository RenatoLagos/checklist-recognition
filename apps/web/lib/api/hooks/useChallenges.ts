// Typed React Query hook: GET /api/v1/challenges.
//
// Mirrors useTemplates verbatim — shared `api` client, tuple key from the
// centralized factory, normalized error for sonner. Server returns results
// "most recently created first" (see list_challenges handler), so the UI
// just renders in order.
//
// No filter args in v1 — the master list shows every challenge the user owns
// regardless of status. Active challenges are visually separated via the
// ChallengeStatusBadge rather than split query keys (simpler cache, fewer
// round-trips when the user flips between tabs).

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type ChallengeRead = components['schemas']['ChallengeRead'];

export function useChallenges() {
  return useQuery<ChallengeRead[]>({
    queryKey: keys.challenges.list(),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/challenges');
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
  });
}
