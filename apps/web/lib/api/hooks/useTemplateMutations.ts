// Mutations on the Template resource — create (Phase 2), update + delete
// (Phase 3, this file).
//
// Conventions (D8, D9, ADR-019):
//   - Body typing comes from the generated schema so any server-side change
//     breaks the call site at compile time.
//   - onSuccess: toast.success + invalidate the keys that the mutation
//     dirties (per D9). create → list; update/delete → list + detail(id).
//   - onError: toast.error(normalizeApiError(err)). We still rethrow so the
//     caller can close the dialog / navigate / stay put as appropriate.
//
// M10 landing invalidation contract:
//   Template metadata edits (paper_size, language, layout_config) AND template
//   deletes affect the landing payload because the BE aggregation walks
//   challenge → page → template → items to compute the per-day percent
//   denominator. A page that points at the template will re-render with the
//   new shape after a template change, so the home page's percent / streak /
//   heatmap can shift. Cheap safety net.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type TemplateCreateBody = components['schemas']['TemplateCreate'];
type TemplateUpdateBody = components['schemas']['TemplateUpdate'];
type TemplateRead = components['schemas']['TemplateRead'];

export function useCreateTemplate() {
  const queryClient = useQueryClient();

  return useMutation<TemplateRead, Error, TemplateCreateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST('/api/v1/templates', {
        body: payload,
      });
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Template created');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.templates.list() }),
        // M10: a fresh template doesn't touch existing landing aggregations
        // immediately, but we keep the invariant simple and uniform — every
        // template / page / scan / challenge mutation invalidates the landing
        // key. Cost is one cheap revalidation; benefit is a single contract.
        queryClient.invalidateQueries({ queryKey: keys.landing.all() }),
      ]);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

/**
 * PATCH /api/v1/templates/{id}. The server bumps `version` if layout-affecting
 * fields change (paper_size / language / layout_config per ADR-010), but the
 * UI doesn't need to special-case that — we invalidate list + detail(id) and
 * both caches re-read with the new version.
 */
export function useUpdateTemplate(id: string) {
  const queryClient = useQueryClient();

  return useMutation<TemplateRead, Error, TemplateUpdateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.PATCH(
        '/api/v1/templates/{template_id}',
        {
          params: { path: { template_id: id } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Template saved');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.templates.list() }),
        queryClient.invalidateQueries({
          queryKey: keys.templates.detail(id),
        }),
        // M10: template metadata can change the layout shape that pages
        // reference — invalidate the landing key so per-day percent /
        // heatmap re-aggregates if pages re-fetch with the new template.
        queryClient.invalidateQueries({ queryKey: keys.landing.all() }),
      ]);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}

/**
 * DELETE /api/v1/templates/{id}. Server soft-deletes and returns 204 — the
 * ORM already-inactive branch is also fine for our UI (idempotent). We return
 * `void` so the caller can await and then navigate away.
 */
export function useDeleteTemplate() {
  const queryClient = useQueryClient();

  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      const { error } = await api.DELETE('/api/v1/templates/{template_id}', {
        params: { path: { template_id: id } },
      });
      if (error) {
        throw new Error(normalizeApiError(error));
      }
    },
    onSuccess: async (_, id) => {
      toast.success('Template deleted');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.templates.list() }),
        queryClient.invalidateQueries({
          queryKey: keys.templates.detail(id),
        }),
        // M10: a soft-deleted template can break (or hide) page references
        // it owns — invalidate the landing key.
        queryClient.invalidateQueries({ queryKey: keys.landing.all() }),
      ]);
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}
