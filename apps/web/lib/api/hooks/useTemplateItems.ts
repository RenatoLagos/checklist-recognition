// Mutations on the TemplateItem resource (Phase 3).
//
// D9 rule — CRITICAL for this file:
//   Every item-level mutation (create / update / delete / reorder) must
//   invalidate BOTH `keys.templates.detail(templateId)` AND
//   `keys.templates.list()`. The server bumps the parent template's
//   `version` field on every item change (ADR-010), and list rows carry
//   that version in their badge, so the master list cache must re-read too.
//
// M10 rule — CRITICAL for the home page:
//   Item-level mutations also invalidate `keys.landing.all()`. The per-day
//   percent on the landing payload is `checked / total_count` where
//   `total_count` = the live TemplateItem rows on the page's template.
//   Adding / removing an item shifts the denominator on every page that
//   uses the template — the heatmap cells, the per-challenge progress, and
//   the streak ("good day" threshold) all recompute. A stale landing cache
//   would silently lie until the next refetch.
//
// Conventions (mirror useTemplateMutations.ts):
//   - Body typing comes from the generated schema (TemplateItemCreate /
//     TemplateItemUpdate / TemplateItemReorderRequest).
//   - onError → toast.error(normalizeApiError(err)), rethrow so the caller
//     can decide (keep inline form open, revert optimistic state, etc.).
//   - onSuccess → toast.success + dual invalidation.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type TemplateItemRead = components['schemas']['TemplateItemRead'];
export type TemplateItemCreateBody =
  components['schemas']['TemplateItemCreate'];
export type TemplateItemUpdateBody =
  components['schemas']['TemplateItemUpdate'];
export type TemplateItemReorderBody =
  components['schemas']['TemplateItemReorderRequest'];

/**
 * Run the dual invalidation the item endpoints require. Factored out here so
 * every hook in this file does the exact same thing — drift between them
 * would silently break the master-list version badge.
 */
async function invalidateTemplateCaches(
  queryClient: ReturnType<typeof useQueryClient>,
  templateId: string,
) {
  await Promise.all([
    queryClient.invalidateQueries({
      queryKey: keys.templates.detail(templateId),
    }),
    queryClient.invalidateQueries({ queryKey: keys.templates.list() }),
    // M10: items are the denominator for per-day percent on the landing
    // payload — every item mutation can move "good day" booleans, which
    // shifts streaks / progress / heatmap.
    queryClient.invalidateQueries({ queryKey: keys.landing.all() }),
  ]);
}

export function useCreateTemplateItem(templateId: string) {
  const queryClient = useQueryClient();

  return useMutation<TemplateItemRead, Error, TemplateItemCreateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST(
        '/api/v1/templates/{template_id}/items',
        {
          params: { path: { template_id: templateId } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Item created');
      await invalidateTemplateCaches(queryClient, templateId);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

export function useUpdateTemplateItem(templateId: string, itemId: string) {
  const queryClient = useQueryClient();

  return useMutation<TemplateItemRead, Error, TemplateItemUpdateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.PATCH(
        '/api/v1/templates/{template_id}/items/{item_id}',
        {
          params: {
            path: { template_id: templateId, item_id: itemId },
          },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Item saved');
      await invalidateTemplateCaches(queryClient, templateId);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

export function useDeleteTemplateItem(templateId: string) {
  const queryClient = useQueryClient();

  return useMutation<void, Error, string>({
    mutationFn: async (itemId) => {
      const { error } = await api.DELETE(
        '/api/v1/templates/{template_id}/items/{item_id}',
        {
          params: {
            path: { template_id: templateId, item_id: itemId },
          },
        },
      );
      if (error) {
        throw new Error(normalizeApiError(error));
      }
    },
    onSuccess: async () => {
      toast.success('Item deleted');
      await invalidateTemplateCaches(queryClient, templateId);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

/**
 * POST /templates/{id}/items/reorder.
 *
 * Per ADR-012 this is a FULL reorder — the payload MUST cover every active
 * item on the template. Partial payloads return 422. The caller builds the
 * complete list; this hook only fires it off.
 */
export function useReorderTemplateItems(templateId: string) {
  const queryClient = useQueryClient();

  return useMutation<TemplateItemRead[], Error, TemplateItemReorderBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST(
        '/api/v1/templates/{template_id}/items/reorder',
        {
          params: { path: { template_id: templateId } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Items reordered');
      await invalidateTemplateCaches(queryClient, templateId);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}
