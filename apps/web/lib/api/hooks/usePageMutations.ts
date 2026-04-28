// Mutations on the PageInstance resource (D10 — dual-invalidation pattern).
//
//   - useCreatePage(challengeId)            → POST   /api/v1/challenges/{challenge_id}/pages
//   - useDeletePage(pageId)                 → DELETE /api/v1/pages/{page_id}
//   - useRenderPage(pageId, challengeId)    → POST   /api/v1/pages/{page_id}/render   (M5)
//
// Conventions (D8, D9, D10, ADR-019):
//   - Body + response types come from the generated schema so any server
//     contract change breaks the call site at compile time.
//   - sonner toast on success / error, with error coerced via
//     `normalizeApiError(err)`.
//
// Invalidation (D10 — THREE keys on mutations that touch a challenge's
// derived counts):
//   - keys.pages.list(challengeId)   — the scoped pages list rows
//   - keys.challenges.detail(cid)    — progress badge / page count on detail
//   - keys.challenges.list()         — master list summary (N/total_days)
//
// `Promise.all` across all three so the mutation's pending state stays
// truthy until every cache has settled — no intermediate render with stale
// data.
//
// D12 exception (M5 render — ADAPTED D10):
//   useRenderPage invalidates ONLY `keys.pages.detail(pageId)` +
//   `keys.pages.list(challengeId)`. It deliberately DROPS
//   `keys.challenges.list()` + `keys.challenges.detail()` because a render
//   does NOT touch the challenge's progress counts — it only flips a
//   page's `pdf_file_path` + `rendered_at`. Invalidating the challenges
//   master list on every render would cause needless sibling-list churn.
//
// Error handling follows the M3 precedent:
//   - 409 on create (duplicate challenge_day, from the unique constraint in
//     migration 0002) surfaces verbatim via `normalizeApiError` and we do
//     NOT invalidate — the existing row hasn't changed.
//   - 422 on `challenge_day > challenge.total_days` falls through the same
//     path; no cache mutation.
//   - 404 on delete (missing or cross-user page) also falls through; the
//     user stays on the page.
//   - 500 on render (renderer crash) falls through; never-orphan invariant
//     is enforced server-side so no cache mutation is needed.

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';
import { type PdfVariant } from '@/lib/schemas/template';

type PageInstanceCreateBody = components['schemas']['PageInstanceCreate'];
type PageInstanceRead = components['schemas']['PageInstanceRead'];
type PageAutoGenerateBody = components['schemas']['PageAutoGenerateRequest'];
type PageAutoGenerateResult = components['schemas']['PageAutoGenerateResponse'];

/**
 * Variables for {@link useRenderPage}. The `variant` is the variant the user
 * picked in {@link PdfVariantPickerDialog}; the server persists the choice
 * back onto the template row so the picker opens highlighted on the
 * previous choice next time. Omit / pass `undefined` to fall back to the
 * template's persisted variant (legacy behavior — what the old "no body"
 * POST did).
 */
export type RenderPageVariables = {
  variant?: PdfVariant;
};

/**
 * POST /api/v1/challenges/{challenge_id}/pages.
 *
 * The body MUST include `template_id` even though Phase 3 specs originally
 * described it as server-derived. See Phase 2 deviation #349: the v1
 * Challenge model has no `template_id` column, so the client pins the
 * template at page-creation time. The router validates ownership and
 * snapshots `template.version` into the page's `template_version`.
 */
export function useCreatePage(challengeId: string) {
  const queryClient = useQueryClient();

  return useMutation<PageInstanceRead, Error, PageInstanceCreateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST(
        '/api/v1/challenges/{challenge_id}/pages',
        {
          params: { path: { challenge_id: challengeId } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Page created');
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.pages.list(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.detail(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        // M10: a fresh page changes the challenge's progress denominator
        // (no scans yet, but the elapsed-days count is what's displayed
        // on the landing card).
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      // 409 (duplicate day) and 422 (day > total_days) both land here. No
      // cache mutation — the server row hasn't changed.
      toast.error(error.message);
    },
  });
}

/**
 * POST /api/v1/challenges/{challenge_id}/pages/auto-generate.
 *
 * Bulk-create the next N missing pages for a challenge. Body is
 * `{count: number}` (1..120 inclusive); the server walks
 * `1..total_days`, finds the first gap, and creates up to `count` new
 * pages (skipping already-present days silently).
 *
 * Idempotent: a retry with the same body never creates duplicates
 * (the day uniqueness invariant + in-walk skip check both enforce
 * it). On success, surfaces the created/skipped counts via toast and
 * invalidates the same key set as `useCreatePage` (D10) plus
 * `keys.landing.all()` (M10 contract — bulk-create changes the
 * landing-card progress).
 */
export function useAutoGeneratePages(challengeId: string) {
  const queryClient = useQueryClient();

  return useMutation<PageAutoGenerateResult, Error, PageAutoGenerateBody>({
    mutationFn: async (payload) => {
      const { data, error } = await api.POST(
        '/api/v1/challenges/{challenge_id}/pages/auto-generate',
        {
          params: { path: { challenge_id: challengeId } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async (result) => {
      // Surface a single, actionable toast. "0 created" can happen when
      // the challenge is already full — the user gets explicit feedback
      // instead of a misleading "Pages generated" with nothing visible.
      if (result.created_count === 0) {
        toast.info('No new pages were generated');
      } else if (result.created_count === 1) {
        toast.success('1 page generated');
      } else {
        toast.success(`${result.created_count} pages generated`);
      }
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.pages.list(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.detail(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        // M10: bulk-creating pages changes the challenge's elapsed
        // day count which the landing card surfaces as progress.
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
 * POST /api/v1/pages/{page_id}/render. Returns 200 with a refreshed
 * `PageInstanceRead` (with `pdf_file_path` + `rendered_at` set) on
 * success, 404 on missing / cross-user page, 500 on renderer failure.
 *
 * Idempotent: re-render overwrites the prior file atomically server-side
 * (temp-then-rename; never-orphan invariant enforced by the handler).
 *
 * `challengeId` is required for the D12 invalidation pattern — see the
 * module header for the rationale on why we skip `keys.challenges.*`
 * here.
 */
export function useRenderPage(pageId: string, challengeId: string) {
  const queryClient = useQueryClient();

  return useMutation<PageInstanceRead, Error, RenderPageVariables | void>({
    mutationFn: async (variables) => {
      // The render endpoint accepts an OPTIONAL body (Phase 4 / picker
      // rework). When the picker hands us a variant we forward it as
      // ``{pdf_variant: ...}``; when the caller omits it (legacy callers)
      // we send NO body so the server falls back to template.pdf_variant.
      // The openapi-fetch client treats an absent body field correctly —
      // FastAPI's ``Body(default_factory=PageRenderRequest)`` defaults to
      // an empty model, which resolves to the same legacy semantics.
      const variant = variables?.variant;
      const { data, error } = await api.POST(
        '/api/v1/pages/{page_id}/render',
        {
          params: { path: { page_id: pageId } },
          ...(variant
            ? { body: { pdf_variant: variant } }
            : { body: {} }),
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('PDF generated');
      // D12: page-local invalidation only. Render does NOT change
      // challenge progress counts, so `keys.challenges.*` is deliberately
      // omitted (adapted D10).
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.pages.detail(pageId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.pages.list(challengeId),
        }),
      ]);
    },
    onError: (error) => {
      // 404 (missing / cross-user) and 500 (renderer crash) both land
      // here. No cache mutation — the server row hasn't moved.
      toast.error(error.message);
    },
  });
}

/**
 * DELETE /api/v1/pages/{page_id}. Returns 204 on success; 404 when the
 * page is missing or not owned by the current user.
 *
 * `challengeId` is required so we can invalidate the parent challenge's
 * caches in the same way `useCreatePage` does — deleting a page drops the
 * challenge's page count / progress badge.
 */
export function useDeletePage(pageId: string, challengeId: string) {
  const queryClient = useQueryClient();

  return useMutation<void, Error, void>({
    mutationFn: async () => {
      const { error } = await api.DELETE('/api/v1/pages/{page_id}', {
        params: { path: { page_id: pageId } },
      });
      if (error) {
        throw new Error(normalizeApiError(error));
      }
    },
    onSuccess: async () => {
      toast.success('Page deleted');
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.pages.list(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.detail(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.challenges.list(),
        }),
        // M10: dropping a page reduces the challenge's elapsed/scanned
        // pool, which can change progress / heatmap on the landing.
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
