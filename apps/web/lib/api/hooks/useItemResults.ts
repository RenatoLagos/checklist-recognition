// Mutation hook for the ItemResult resource (D10).
//
//   - useUpsertItemResult(pageId) → PUT /api/v1/pages/{page_id}/items/{template_item_id}
//
// Checkbox-only invariant (ADR-039 — promoted to v1 product invariant via
// migration 0006). The body is `{value_bool: boolean}` only; the polymorphic
// legs (text / number) and the exactly-one-of validator were removed from
// the API surface.
//
// Invalidation scope (D10 — SINGLE key for the page detail; M10 adds the
// landing key):
//   - keys.pages.detail(pageId) — item_results are embedded in the page
//     read response, so the page detail is the only cache carrying them.
//     We deliberately do NOT invalidate the pages list: list rows expose
//     only page-level metadata, not item_results.
//   - keys.landing.all() — item_results are the input to the landing
//     payload's per-day percent / streak / progress / heatmap. Toggling a
//     checkbox can flip a "good day" boolean which moves the streak and
//     a heatmap cell, so the home page must invalidate.
//
// Error handling:
//   - 404 — page or template_item not resolvable through the user's scope.
//   - 422 — schema violation on the body (rare, since `{value_bool}` is the
//           only shape the server accepts).
//   Both fall through onError; no cache mutation.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type ItemResultUpsertBody =
  components['schemas']['ItemResultUpsertRequest'];
type ItemResultRead = components['schemas']['ItemResultRead'];

/**
 * PUT /api/v1/pages/{page_id}/items/{template_item_id}.
 *
 * The variables carry BOTH the target `template_item_id` and the body so
 * callers can wire the mutation once per row (ADR-018 — per-row RHF).
 */
export type UpsertItemResultVariables = {
  templateItemId: string;
  body: ItemResultUpsertBody;
};

export function useUpsertItemResult(pageId: string) {
  const queryClient = useQueryClient();

  return useMutation<ItemResultRead, Error, UpsertItemResultVariables>({
    mutationFn: async ({ templateItemId, body }) => {
      const { data, error } = await api.PUT(
        '/api/v1/pages/{page_id}/items/{template_item_id}',
        {
          params: {
            path: { page_id: pageId, template_item_id: templateItemId },
          },
          body,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Saved');
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.pages.detail(pageId),
        }),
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
