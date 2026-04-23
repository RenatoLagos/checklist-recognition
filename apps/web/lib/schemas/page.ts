// Hand-written Zod schema for the PageInstance create payload (ADR-016).
//
// Why hand-written, not generated from the OpenAPI schema:
//   - Product messaging beats raw pydantic phrasing surfaced from the server.
//   - Client validation is a UX decision; server validation is a CONTRACT
//     decision. They share bounds but not copy.
//
// Bounds mirror the server (Pydantic 2 + Phase 2 router):
//   - template_id:   UUID (router 404s on foreign template)
//   - challenge_day: int >= 1 (upper bound enforced at router because it
//                    depends on challenge.total_days dynamic context)
//   - iso_date:      ISO-8601 YYYY-MM-DD
//   - display_date:  1..128 chars, verbatim rendered string ("Lunes 04 de
//                    Abril") — stored as-is so later locale changes do not
//                    mutate archived pages.
//
// Phase 2 deviation propagation (#349): the server requires `template_id`
// on the POST body because Challenge has no `template_id` column. The
// association is pinned at page-creation time; the client supplies it
// from the selected challenge's working template.
//
// No `.default()` ban: Zod v4 + @hookform/resolvers v5 splits input/output
// types when schemas carry `.default()`, which breaks RHF's `Resolver<T>`
// generic. Defaults live in RHF `defaultValues` instead (see D11 in M3).

import { z } from 'zod';

// Matches server's `Format: date` — YYYY-MM-DD. The <input type="date"> in
// a form would emit this shape already; we validate the literal for parity
// with challenge.ts.
const isoDateRegex = /^\d{4}-\d{2}-\d{2}$/;

// Loose UUID regex (v4 or v7). The server rejects malformed UUIDs with 422
// anyway; the client check exists to catch typos before round-tripping.
const uuidRegex =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const pageCreateSchema = z.object({
  template_id: z
    .string()
    .regex(uuidRegex, 'Template id must be a valid UUID'),
  challenge_day: z
    .number({ message: 'Day must be a number' })
    .int('Day must be a whole number')
    .gte(1, 'Day must be 1 or greater'),
  iso_date: z
    .string()
    .regex(isoDateRegex, 'Date must be a valid ISO date (YYYY-MM-DD)'),
  display_date: z
    .string()
    .trim()
    .min(1, 'Display date is required')
    .max(128, 'Display date must be 128 characters or fewer'),
});

export type PageCreateInput = z.infer<typeof pageCreateSchema>;
