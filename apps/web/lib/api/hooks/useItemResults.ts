// Mutation hook for the ItemResult resource (D10).
//
//   - useUpsertItemResult(pageId) → PUT /api/v1/pages/{page_id}/items/{template_item_id}
//
// The server enforces exactly-one-of (value_bool / value_text / value_number)
// at both the Pydantic wire layer (422) and the DB CHECK layer (ADR-021).
// The caller supplies the `template_item_id` and a body with the single
// value field matching the target template item's `type`.
//
// Invalidation scope (D10 — SINGLE key):
//   - keys.pages.detail(pageId) — item_results are embedded in the page
//     read response, so the page detail is the only cache carrying them.
//     We deliberately do NOT invalidate the pages list: list rows expose
//     only page-level metadata, not item_results.
//
// Phase 2 deviation propagation (#349): the server rejects `value_text=""`
// with 422 ("DELETE to clear"). The client must normalize empty text to
// either a DELETE call (Phase 4/5 — not wired in M4) or skip the PUT
// entirely. The Zod `itemResultTextSchema` blocks an empty submit at the
// form layer; this hook trusts the schema and forwards the body as-is.
//
// Error handling:
//   - 404 — page or template_item not resolvable through the user's scope.
//   - 422 — type mismatch (e.g. `value_bool` on a text item), or exactly-
//           one-of violation.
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
      await queryClient.invalidateQueries({
        queryKey: keys.pages.detail(pageId),
      });
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}
