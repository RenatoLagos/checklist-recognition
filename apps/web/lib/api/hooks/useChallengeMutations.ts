// Mutations on the Challenge resource. Phase 4 surfaces CREATE only —
// UPDATE (status FSM transitions) and DELETE come with Phase 5.
//
// Conventions (D8, D9, ADR-019):
//   - Body + response types come from the generated schema so any server
//     contract change breaks the call site at compile time.
//   - onSuccess: toast.success + invalidate the dirtied keys.
//       * create → invalidate keys.challenges.list()
//   - onError: toast.error(normalizeApiError(err)). The error is still
//     rethrown so the dialog can keep itself open on failure.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type ChallengeCreateBody = components['schemas']['ChallengeCreate'];
type ChallengeRead = components['schemas']['ChallengeRead'];

export function useCreateChallenge() {
  const queryClient = useQueryClient();

  return useMutation<ChallengeRead, Error, ChallengeCreateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST('/api/v1/challenges', {
        body: payload,
      });
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Challenge created');
      await queryClient.invalidateQueries({
        queryKey: keys.challenges.list(),
      });
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}
