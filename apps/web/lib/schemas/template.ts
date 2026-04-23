// Hand-written Zod schemas for the Template resource (ADR-016).
//
// Why hand-written instead of generating from the OpenAPI schema:
//   - We want rich client-side messages ("Name is required") — not the raw
//     pydantic phrasing bubbled up by the generator.
//   - Server contract evolves: the OpenAPI schema is REQUEST shape truth,
//     but client validation is a PRODUCT decision. We keep the bounds in
//     sync manually; tests on both ends catch drift.
//
// Bounds mirror the server (SQLAlchemy + pydantic):
//   - name / title: 1..255 chars (min_length=1 on the server, CHECK constraint)
//   - subtitle: optional, <= 255 chars
//   - paper_size: 'A4' | 'Letter' (A5 is declared on the server but not
//     offered in the v1 UI — keeping the client closed-set tight).
//   - language: 'es' | 'en'
//
// Export the inferred input type so hook consumers get exhaustive TS
// narrowing without restating field names.

import { z } from 'zod';

export const PAPER_SIZES = ['A4', 'Letter'] as const;
export const LANGUAGES = ['es', 'en'] as const;

export const templateCreateSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, 'Name is required')
    .max(255, 'Name must be 255 characters or fewer'),
  title: z
    .string()
    .trim()
    .min(1, 'Title is required')
    .max(255, 'Title must be 255 characters or fewer'),
  subtitle: z
    .string()
    .trim()
    .max(255, 'Subtitle must be 255 characters or fewer')
    .optional(),
  // No `.default()` here: defaults live in the form's `defaultValues` so
  // RHF's input/output types stay aligned. (Zod `.default()` makes the
  // INPUT optional but OUTPUT required, which breaks zodResolver's Resolver
  // generic under @hookform/resolvers v5.)
  paper_size: z.enum(PAPER_SIZES),
  language: z.enum(LANGUAGES),
});

export type TemplateCreateInput = z.infer<typeof templateCreateSchema>;

// Update schema — every field optional. Bounds match the create schema so
// the user sees the same messages when editing. `subtitle` is kept nullable
// because the server accepts `null` to clear the column; the form collapses
// empty strings to `null` on submit.
//
// Important: we do NOT use `.default()` (Zod v4 + RHF resolver typing; see
// note on templateCreateSchema above). Defaults are always provided in the
// form's `defaultValues` built from the template prop.
export const templateUpdateSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, 'Name is required')
    .max(255, 'Name must be 255 characters or fewer')
    .optional(),
  title: z
    .string()
    .trim()
    .min(1, 'Title is required')
    .max(255, 'Title must be 255 characters or fewer')
    .optional(),
  subtitle: z
    .string()
    .trim()
    .max(255, 'Subtitle must be 255 characters or fewer')
    .optional(),
  paper_size: z.enum(PAPER_SIZES).optional(),
  language: z.enum(LANGUAGES).optional(),
});

export type TemplateUpdateInput = z.infer<typeof templateUpdateSchema>;
