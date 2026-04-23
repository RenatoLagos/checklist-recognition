// Hand-written Zod schemas for the TemplateItem resource (ADR-016).
//
// Bounds mirror the server (pydantic + DB CHECKs):
//   - label:        1..255 chars (min_length=1 on the server, CHECK constraint)
//   - description:  optional, <= 1024 chars
//   - type:         'checkbox' | 'text' | 'number'   (closed literal)
//   - position_index: >= 0 integer (optional on create — server appends)
//   - is_required:  boolean (defaults to false; handled in RHF defaultValues)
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

export const TEMPLATE_ITEM_TYPES = ['checkbox', 'text', 'number'] as const;
export type TemplateItemType = (typeof TEMPLATE_ITEM_TYPES)[number];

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
  type: z.enum(TEMPLATE_ITEM_TYPES),
  // The server computes position_index on create when omitted ("append"),
  // so callers normally don't include it. Kept optional here for the rare
  // case a caller wants to insert at a specific index.
  position_index: z
    .number()
    .int('Position must be a whole number')
    .min(0, 'Position must be zero or greater')
    .optional(),
  is_required: z.boolean().optional(),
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
  type: z.enum(TEMPLATE_ITEM_TYPES).optional(),
  position_index: z
    .number()
    .int('Position must be a whole number')
    .min(0, 'Position must be zero or greater')
    .optional(),
  is_required: z.boolean().optional(),
  is_active: z.boolean().optional(),
});

export type TemplateItemUpdateInput = z.infer<typeof templateItemUpdateSchema>;
