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

// PDF design variants (M9 / migration 0007). The server enum is closed at
// {default, corporate, elegant}; the create form picks one and the renderer
// dispatches to a per-variant CSS template. Adding a fourth variant is a
// migration + CSS file + this constant.
export const PDF_VARIANTS = ['default', 'corporate', 'elegant'] as const;
export type PdfVariant = (typeof PDF_VARIANTS)[number];

// Labels + short taglines surfaced in the picker modal. Keep them product-side
// copy: anything user-visible lives here so a designer can edit without
// touching component code.
//
// `tagline` is the badge-style short copy under the card label — "Sans-serif ·
// Teal accent" reads better than a prose sentence when the user is scanning
// three thumbnails side by side. The middle-dot separator is a soft typographic
// list marker (U+00B7).
export const PDF_VARIANT_LABELS: Record<
  PdfVariant,
  { label: string; tagline: string }
> = {
  default: {
    label: 'Default',
    tagline: 'Sans-serif · Teal accent · Editorial',
  },
  corporate: {
    label: 'Corporate',
    tagline: 'Navy · Banded day · Zebra rows',
  },
  elegant: {
    label: 'Elegant',
    tagline: 'Serif italic · Bordeaux · Ornament',
  },
};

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
  // Optional at the schema level so callers can omit it (server defaults to
  // 'default'), but the create form always sends one explicitly via its
  // `defaultValues` — same pattern as paper_size / language.
  pdf_variant: z.enum(PDF_VARIANTS).optional(),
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
  pdf_variant: z.enum(PDF_VARIANTS).optional(),
});

export type TemplateUpdateInput = z.infer<typeof templateUpdateSchema>;
