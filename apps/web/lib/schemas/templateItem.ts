// Hand-written Zod schemas for the TemplateItem resource (ADR-016).
//
// Bounds mirror the server (pydantic + DB CHECKs):
//   - label:          1..255 chars (min_length=1 on the server, CHECK constraint)
//   - description:    optional, <= 1024 chars
//   - position_index: >= 0 integer (optional on create — server appends)
//   - is_required:    boolean (defaults to false; handled in RHF defaultValues)
//   - weekdays_mask:  7-bit bitmask in [0, 127]. Bit 0 = Monday … bit 6 =
//                     Sunday (matches Python's `datetime.date.weekday()`),
//                     so the server's render filter is a single bit-test.
//                     Defaults to 127 (all days) — backwards-compatible
//                     with every legacy item ever created.
//
// Checkbox-only invariant (ADR-039 — promoted to v1 product invariant via
// migration 0006). Template items no longer carry a `type` field — every
// item is implicitly a checkbox. The polymorphic legs (text / number) were
// removed from the DB, the API surface, and the renderer.
//
// No `.default()` in schemas fed to zodResolver — Zod v4 + @hookform/resolvers
// v5 splits input/output types in that case and breaks RHF's `Resolver<T>`
// generic. Defaults live in RHF `defaultValues` instead (see the row / add
// components).
//
// Update schema is the same shape with every field optional so a PATCH call
// can touch a single column. `is_active` is editable too (soft-hide), even
// though v1 doesn't hard-delete soft-hides — forward-compat with ADR-011.

import { z } from 'zod';

export const WEEKDAYS_MASK_ALL = 127 as const;
/** Bit positions matching Python's `datetime.date.weekday()`. */
export const WEEKDAY_BITS = {
  Monday: 0,
  Tuesday: 1,
  Wednesday: 2,
  Thursday: 3,
  Friday: 4,
  Saturday: 5,
  Sunday: 6,
} as const;

export const templateItemCreateSchema = z.object({
  label: z
    .string()
    .trim()
    .min(1, 'Label is required')
    .max(255, 'Label must be 255 characters or fewer'),
  description: z
    .string()
    .trim()
    .max(1024, 'Description must be 1024 characters or fewer')
    .optional(),
  // The server computes position_index on create when omitted ("append"),
  // so callers normally don't include it. Kept optional here for the rare
  // case a caller wants to insert at a specific index.
  position_index: z
    .number()
    .int('Position must be a whole number')
    .min(0, 'Position must be zero or greater')
    .optional(),
  is_required: z.boolean().optional(),
  // Per-item weekday filter. Optional on create — when omitted, the
  // server's column-level default (127) wins, so the new item recurs
  // on every day of the week (legacy behavior).
  weekdays_mask: z
    .number()
    .int('Weekdays mask must be a whole number')
    .min(0, 'Weekdays mask must be zero or greater')
    .max(127, 'Weekdays mask must fit in 7 bits (<= 127)')
    .optional(),
});

export type TemplateItemCreateInput = z.infer<typeof templateItemCreateSchema>;

export const templateItemUpdateSchema = z.object({
  label: z
    .string()
    .trim()
    .min(1, 'Label is required')
    .max(255, 'Label must be 255 characters or fewer')
    .optional(),
  description: z
    .string()
    .trim()
    .max(1024, 'Description must be 1024 characters or fewer')
    .optional(),
  position_index: z
    .number()
    .int('Position must be a whole number')
    .min(0, 'Position must be zero or greater')
    .optional(),
  is_required: z.boolean().optional(),
  is_active: z.boolean().optional(),
  weekdays_mask: z
    .number()
    .int('Weekdays mask must be a whole number')
    .min(0, 'Weekdays mask must be zero or greater')
    .max(127, 'Weekdays mask must fit in 7 bits (<= 127)')
    .optional(),
});

export type TemplateItemUpdateInput = z.infer<typeof templateItemUpdateSchema>;
