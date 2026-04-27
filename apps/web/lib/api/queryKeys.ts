// Centralized React Query key factory (ADR-019 + D9).
//
// Every cache key used across the app lives here. Two rules, both load-bearing:
//
//   1. Keys are TUPLES, not objects. Tuples are stable under React Query's
//      deep-equality check, work with `invalidateQueries({ queryKey })` partial
//      matching, and are cheap to read in devtools.
//
//   2. Item mutations on a template (item create/update/delete/reorder) bump
//      the parent template's `version` field on the server. That field is
//      ALSO carried in list rows, so every item-level mutation MUST invalidate
//      BOTH the detail key AND the list key:
//
//          queryClient.invalidateQueries({ queryKey: keys.templates.detail(id) });
//          queryClient.invalidateQueries({ queryKey: keys.templates.list() });
//
//      See D9 in the design doc.
//
// Scope rule: no hook outside this module should construct a raw tuple. If you
// find yourself typing `['templates', id]` somewhere else, add a factory here
// and import it.

export const keys = {
  me: () => ['me'] as const,

  templates: {
    all: () => ['templates'] as const,
    list: () => ['templates'] as const,
    detail: (id: string) => ['templates', id] as const,
  },

  challenges: {
    all: () => ['challenges'] as const,
    list: () => ['challenges'] as const,
    detail: (id: string) => ['challenges', id] as const,
  },

  // M4 (page-instances-and-runs). Tuple literals with `as const` preserve
  // structural typing so React Query's partial-prefix matching works:
  // invalidating `['challenges']` cascades to every challenge's pages list.
  //
  // Dual-invalidation contract (D10): a page create/delete bumps the parent
  // challenge's derived page count, so mutations MUST invalidate ALL THREE:
  //   - keys.pages.list(challengeId)     — the scoped pages list
  //   - keys.challenges.detail(cid)      — progress badge on challenge detail
  //   - keys.challenges.list()           — master list may surface N/total_days
  pages: {
    all: () => ['pages'] as const,
    list: (challengeId: string) =>
      ['challenges', challengeId, 'pages'] as const,
    detail: (pageId: string) => ['pages', pageId] as const,
  },

  // M7 (scan-pipeline). Two key shapes:
  //   - `keys.scans.all()`            — `['scans']`            partial-match
  //                                     bucket (invalidate-all-scans).
  //   - `keys.scans.detail(scanId)`   — `['scans', scanId]`    polling key.
  //
  // No list key in M7 — there's no UI surface that lists every scan; the
  // wizard always navigates from the page detail to a single freshly-created
  // scan. Adding a list key would be premature scaffolding (D-M7-keys).
  //
  // Confirm-mutation invalidation (M7 design #625 + D12-derived):
  //   - keys.scans.detail(scanId)        — status flips post-confirm.
  //   - keys.pages.detail(pageId)        — item_results just changed.
  //   - keys.pages.list(challengeId)     — progress badge may change.
  //   We deliberately do NOT invalidate `keys.challenges.*` (D12 pattern):
  //   confirm doesn't touch the challenge's page count — only an existing
  //   page's item_results.
  scans: {
    all: () => ['scans'] as const,
    detail: (scanId: string) => ['scans', scanId] as const,
  },

  // M10 (profile-landing). Single aggregated payload that powers `/`.
  //
  // The `windowDays` parameter narrows the heatmap window — it's part of the
  // key so distinct windows are cached separately. `all()` is the
  // partial-match bucket every M10-touching mutation invalidates from.
  //
  // Mutation-invalidation contract (per design): every mutation that creates
  // or modifies a Scan, Challenge, or PageInstance MUST invalidate
  // `keys.landing.all()` — the landing payload reflects fresh aggregations,
  // so a stale cache after the user creates / confirms / completes anything
  // would silently lie on the home page. Templates are also wired in for the
  // same reason (a brand new template can change a card's "items checked"
  // shape via item count if the user picks it for a new page later) — cheap
  // safety net, no perceptible cost.
  landing: {
    all: () => ['landing'] as const,
    detail: (windowDays?: number) =>
      windowDays === undefined
        ? (['landing'] as const)
        : (['landing', windowDays] as const),
  },
} as const;

export type QueryKeys = typeof keys;
