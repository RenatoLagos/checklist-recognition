// Barrel export for typed React Query hooks wrapping the Daymark API.
//
// Add new hooks as `./use<Resource>.ts` (e.g. useTemplates, useTemplate,
// useCreateTemplate, etc.) and re-export them from here.
//
// Convention (ADR-019 + D9):
//   - One hook per query or mutation endpoint.
//   - Queries use `keys.<resource>.list() | detail(id)` from queryKeys.ts.
//   - Mutations call `queryClient.invalidateQueries` against the SAME key
//     factory on success. Item-level mutations on templates must invalidate
//     BOTH `keys.templates.detail(id)` AND `keys.templates.list()` because
//     the server bumps the parent's `version` field, which is carried in
//     list rows too.
//   - Errors are coerced via `normalizeApiError(body)` before being thrown
//     so callers only deal with plain `Error` / `string`.

export { useMe } from './useMe';
export type { MeResponse } from './useMe';

export { useTemplates } from './useTemplates';
export type { TemplateRead } from './useTemplates';

export { useTemplate, ApiError } from './useTemplate';

export {
  useCreateTemplate,
  useUpdateTemplate,
  useDeleteTemplate,
} from './useTemplateMutations';

export {
  useCreateTemplateItem,
  useUpdateTemplateItem,
  useDeleteTemplateItem,
  useReorderTemplateItems,
} from './useTemplateItems';
export type {
  TemplateItemRead,
  TemplateItemCreateBody,
  TemplateItemUpdateBody,
  TemplateItemReorderBody,
} from './useTemplateItems';

export { useChallenges } from './useChallenges';
export type { ChallengeRead } from './useChallenges';

export { useChallenge } from './useChallenge';

export {
  useCreateChallenge,
  useUpdateChallenge,
  useDeleteChallenge,
} from './useChallengeMutations';

// M4 — page-instances-and-runs.
export { usePages, usePage } from './usePages';
export type { PageInstanceRead } from './usePages';

export { useCreatePage, useDeletePage, useRenderPage } from './usePageMutations';

export { useUpsertItemResult } from './useItemResults';
export type { UpsertItemResultVariables } from './useItemResults';

// M7 — scan-pipeline.
export { useScan } from './useScans';
export type { ScanReadResponse, UseScanOptions } from './useScans';

export { useUploadScan, useConfirmScan } from './useScanMutations';
export type { UploadScanVariables } from './useScanMutations';

// M10 — profile-landing.
export { useLanding } from './useLanding';
export type { UseLandingOptions } from './useLanding';
