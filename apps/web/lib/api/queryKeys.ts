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
} as const;

export type QueryKeys = typeof keys;
