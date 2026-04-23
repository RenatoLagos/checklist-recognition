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
} as const;

export type QueryKeys = typeof keys;
