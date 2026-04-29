// Mutations on the Scan resource (M7 — D12-derived invalidation).
//
//   - useUploadScan()                                    → POST   /api/v1/scans
//   - useConfirmScan(scanId, pageId, challengeId)        → PATCH  /api/v1/scans/{scan_id}/confirm
//
// Conventions (D8, D9, D10, ADR-019):
//   - Body + response types come from the generated schema so any server
//     contract change breaks the call site at compile time.
//   - sonner toast on success / error, with error coerced via
//     `normalizeApiError(err)`.
//
// Upload contract (POST /api/v1/scans):
//   The router accepts ONLY multipart/form-data with a single `image` field
//   (per the OpenAPI body schema `Body_create_scan_api_v1_scans_post`). The
//   openapi-fetch client is JSON-first; for multipart we build the FormData
//   ourselves and forward it via the `bodySerializer` escape hatch so the
//   client doesn't try to JSON-stringify a File.
//
//   On 202 the body is `ScanCreateResponse` (`scan_id` + pinned
//   `processing_status: 'pending'`). The wizard immediately transitions to
//   the polling state with the returned `scan_id`.
//
//   Error surface:
//     - 413 (payload > 15MB)             → "payload_too_large" via toast
//     - 415 (bad magic bytes / unsupported format) → "unsupported_media_type"
//     - 422 (missing `image` field)      → coerced from validation array
//     - 500 (disk write failure)         → "internal_error"
//
// Confirm contract (PATCH /api/v1/scans/{scan_id}/confirm):
//   The router upserts `item_results` rows from the user-confirmed values.
//   See ADR-042 (review-then-commit) — `corrected_manually` flips when the
//   submitted bool differs from `raw_cv[item_id].value=='filled'`.
//
//   Invalidation (D12-derived — three keys, NOT touching `keys.challenges.*`):
//     - keys.scans.detail(scanId)        — status field may change
//     - keys.pages.detail(pageId)        — item_results just changed
//     - keys.pages.list(challengeId)     — progress badge may change on list
//
//   We deliberately drop `keys.challenges.*` because confirm doesn't touch
//   the challenge's page count or total_days — only the existing page's
//   item_results count flips. Same justification as M5's `useRenderPage`
//   (D12).

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

type ScanCreateResponse = components['schemas']['ScanCreateResponse'];
type ScanReadResponse = components['schemas']['ScanReadResponse'];
type ScanConfirmRequest = components['schemas']['ScanConfirmRequest'];

export type UploadScanVariables = {
  /** The user-picked / camera-captured image. */
  file: File;
};

/**
 * Translate the raw backend error tokens that POST /api/v1/scans emits
 * (``detail: "unsupported_media_type"`` etc.) into copy a user can act on.
 * Exported so the inline error pane in ScanUpload can reuse the same
 * string the toast shows — single source of truth.
 */
export function translateUploadError(message: string): string {
  switch (message) {
    case 'unsupported_media_type':
      return 'Formato no soportado. La foto debe ser JPG o PNG.';
    case 'payload_too_large':
      return 'La foto es demasiado grande. Tomala de nuevo a menor resolución (o sacala con menos detalle).';
    default:
      return message;
  }
}

/**
 * POST /api/v1/scans — multipart upload.
 *
 * Returns the freshly-created `scan_id` on 202 so the caller can transition
 * to the polling state. We invalidate the partial-prefix `keys.scans.all()`
 * bucket so any future pickle-up of an existing scan list (none in M7) would
 * refresh — currently a no-op against an empty bucket but cheap and future-
 * proof.
 *
 * The body is built as multipart FormData; openapi-fetch's `bodySerializer`
 * escape hatch hands the FormData directly to fetch instead of running it
 * through JSON.stringify (the default).
 */
export function useUploadScan() {
  const queryClient = useQueryClient();

  return useMutation<ScanCreateResponse, Error, UploadScanVariables>({
    mutationFn: async ({ file }) => {
      // Multipart body. The OpenAPI schema names the field `image`; the
      // router reads it via `image: UploadFile = File(...)`.
      const formData = new FormData();
      formData.append('image', file);

      // openapi-fetch v0.17's default `bodySerializer` already detects
      // FormData and forwards it as-is (browser sets multipart boundary
      // automatically). We just need to silence the schema-typed body
      // parameter — the OpenAPI body schema typed `image: string` (binary
      // serialization), but at runtime we hand fetch() a real File via
      // FormData. Cast through unknown to thread the strict generic.
      const { data, error } = await api.POST('/api/v1/scans', {
        body: formData as unknown as components['schemas']['Body_create_scan_api_v1_scans_post'],
      });

      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      // No success toast here — the wizard's "Procesar" step indicator
      // signals progress without doubling up. Sonner stays for errors.
      // M10: a freshly uploaded scan can flip a heatmap cell from
      // "no entry" to "filled" once the pipeline ingests it. Invalidating
      // the landing key here is mostly preventive — the actual percent
      // numbers come from the confirm step which has its own invalidation
      // — but kicking the cache once at upload makes the home page's
      // heatmap reactive even if the user never explicitly confirms.
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.scans.all(),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      // 413 / 415 / 422 / 500 all land here. No cache mutation — the
      // server row hasn't moved. We translate the raw backend tokens
      // (e.g. ``unsupported_media_type``) into Rioplatense copy so the
      // toast is actionable. Anything we don't recognize falls through
      // verbatim.
      toast.error(translateUploadError(error.message));
    },
  });
}

/**
 * PATCH /api/v1/scans/{scan_id}/confirm.
 *
 * UPSERTs `item_results` rows from the user-confirmed values. On success the
 * scan's `processing_status` stays at `completed`/`needs_review` (the row
 * itself doesn't transition), but the page's item_results have changed —
 * hence the dual-page invalidation.
 *
 * `pageId` and `challengeId` are passed in by the wizard so we can wire the
 * D12 invalidation pattern without round-tripping the scan envelope twice.
 *
 * Sonner success toast on commit; error toast on 4xx/5xx.
 */
export function useConfirmScan(
  scanId: string,
  pageId: string,
  challengeId: string,
) {
  const queryClient = useQueryClient();

  return useMutation<ScanReadResponse, Error, ScanConfirmRequest>({
    mutationFn: async (payload) => {
      const { data, error } = await api.PATCH(
        '/api/v1/scans/{scan_id}/confirm',
        {
          params: { path: { scan_id: scanId } },
          body: payload,
        },
      );
      if (error || !data) {
        throw new Error(normalizeApiError(error));
      }
      return data;
    },
    onSuccess: async () => {
      toast.success('Resultados guardados');
      // D12-derived: page-local + scan-local invalidation. NOT
      // `keys.challenges.*` — confirm doesn't touch challenge counts.
      // M10: confirm flips item_results, which IS what the landing
      // payload's per-day percent + heatmap + good-day-driven progress
      // and streak are computed from. Invalidate the landing key so the
      // home page reflects the freshly confirmed scan immediately.
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: keys.scans.detail(scanId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.pages.detail(pageId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.pages.list(challengeId),
        }),
        queryClient.invalidateQueries({
          queryKey: keys.landing.all(),
        }),
      ]);
    },
    onError: (error) => {
      // 404 / 422 / 500 fall through. No cache mutation.
      toast.error(error.message);
    },
  });
}
