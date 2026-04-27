// Mutations on the Challenge resource — create (Phase 4), update + delete
// (Phase 5, this file).
//
// Conventions (D8, D9, ADR-019):
//   - Body + response types come from the generated schema so any server
//     contract change breaks the call site at compile time.
//   - onSuccess: toast.success + invalidate the dirtied keys.
//       * create → invalidate keys.challenges.list() + keys.landing.all()
//       * update(id) → invalidate list() + detail(id) + keys.landing.all()
//       * delete(id) → invalidate list() + detail(id) + keys.landing.all()
//   - onError: toast.error(normalizeApiError(err)). The error is still
//     rethrown so callers can close the dialog / stay on the page.
//
// M10 landing invalidation contract:
//   Every challenge mutation (create / update / delete, including the FSM
//   status transitions) MUST also invalidate `keys.landing.all()`. The
//   landing payload aggregates global stats, the per-challenge cards, and
//   the heatmap from the live state of the user's challenges, so a stale
//   cache after mutating a challenge would silently lie on the home page.
//
// Status FSM + 422 handling:
//   The server enforces the FSM in the router (_validate_status_transition)
//   and returns HTTP 422 with a descriptive detail like "Cannot transition
//   challenge from 'completed' to 'active'". We do NOT invalidate on 422 —
//   the server row hasn't changed. normalizeApiError unpacks both string
//   details and pydantic error arrays, so the toast reads the server's
//   reason verbatim.
//
// Delete 409 handling:
//   DELETE /api/v1/challenges/{id} returns 409 when a page_instance
//   references the row (introduced in M5). We surface the server detail
//   via toast and DO NOT invalidate the caches — the row still exists, and
//   the user should stay on the page to see why deletion failed.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type ChallengeCreateBody = components['schemas']['ChallengeCreate'];
type ChallengeUpdateBody = components['schemas']['ChallengeUpdate'];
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
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        // M10: a new challenge changes total / in-progress counts on the
        // landing payload AND adds a card.
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

/**
 * PATCH /api/v1/challenges/{id}. Covers BOTH metadata edits (name,
 * description, total_days, dates) AND status transitions driven by the
 * StatusTransitionButtons component. The server FSM validates transitions
 * and 422s on forbidden moves; normalizeApiError surfaces the reason.
 *
 * We invalidate BOTH list() AND detail(id) on success — list rows carry the
 * status field which drives the badge on /challenges, so a "Mark completed"
 * click from the detail page needs the master list to reflect the new badge
 * the next time the user navigates back.
 */
export function useUpdateChallenge(id: string) {
  const queryClient = useQueryClient();

  return useMutation<ChallengeRead, Error, ChallengeUpdateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.PATCH(
        '/api/v1/challenges/{challenge_id}',
        {
          params: { path: { challenge_id: id } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async (_, variables) => {
      // Different copy for status-only transitions vs metadata edits so the
      // toast tells the user WHAT happened. The server update response is
      // the same shape either way — only the payload differs.
      const onlyStatus =
        variables.status !== undefined &&
        Object.keys(variables).every((k) => k === 'status');
      toast.success(onlyStatus ? 'Status updated' : 'Challenge saved');
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.detail(id),
        }),
        // M10: status flips to completed/abandoned change global stats AND
        // freeze the card's streak / progress on the landing payload;
        // metadata edits change the card's rendered name / dates.
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      // 422 (forbidden transition) falls through here — we do NOT invalidate
      // because the row hasn't changed. The toast carries the server's
      // descriptive detail verbatim.
      toast.error(error.message);
    },
  });
}

/**
 * DELETE /api/v1/challenges/{id}. Returns 204 on success or 409 when a
 * page_instance references the row (M5+).
 *
 * On 409 we toast the server detail and DO NOT invalidate — the row still
 * exists, so we keep the cache and the user stays on the detail page. On
 * success we invalidate list + detail; the caller (DeleteChallengeButton)
 * then routes away from /challenges/[id].
 */
export function useDeleteChallenge() {
  const queryClient = useQueryClient();

  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      const { error } = await api.DELETE(
        '/api/v1/challenges/{challenge_id}',
        { params: { path: { challenge_id: id } } },
      );
      if (error) {
        throw new Error(normalizeApiError(error));
      }
    },
    onSuccess: async (_, id) => {
      toast.success('Challenge deleted');
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.detail(id),
        }),
        // M10: dropping a challenge changes total / in-progress / completed
        // counts on the landing payload.
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      // 409 (linked page_instance) lands here — normalizeApiError already
      // carries the server's "referenced by N page_instance row(s)" text.
      toast.error(error.message);
    },
  });
}
