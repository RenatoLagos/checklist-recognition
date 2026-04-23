// Mutations on the Template resource — Phase 2 covers CREATE only.
// Update / delete land in Phase 3 alongside the detail route.
//
// Conventions (D8, D9, ADR-019):
//   - Body typing is pulled from the generated schema (`TemplateCreate`), so
//     any server-side change to required fields breaks the call site at
//     compile time.
//   - onSuccess: toast.success + invalidate keys.templates.list(). We do NOT
//     touch detail keys here — the list is the only cache the create flow
//     pollutes.
//   - onError: toast.error(normalizeApiError(err)). The caller still receives
//     the throw so it can decide to keep the dialog open, redirect, etc.
//   - The mutation returns the newly-created TemplateRead so the dialog can
//     router.push to the detail page.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type TemplateCreateBody = components['schemas']['TemplateCreate'];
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
      await queryClient.invalidateQueries({ queryKey: keys.templates.list() });
    },
    onError: (error) => {
      toast.error(error.message);
    },
  });
}
