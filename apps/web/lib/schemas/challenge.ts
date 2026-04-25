// Hand-written Zod schemas for the Challenge resource (ADR-016).
//
// Why hand-written, not generated from the OpenAPI schema:
//   - Product messaging ("Name is required", "end_date must be on or after
//     start_date") beats raw pydantic phrasing bubbled up from the server.
//   - Client validation is a UX decision, server validation is a CONTRACT
//     decision — two separate concerns that share bounds but not copy.
//
// Bounds mirror the server (SQLAlchemy + pydantic):
//   - name:        1..255 chars (min_length=1)
//   - description: optional, <= 1024 chars (matches DB column width)
//   - total_days:  int > 0 (pydantic gt=0)
//   - start_date:  ISO-8601 date (YYYY-MM-DD)
//   - end_date:    optional ISO-8601 date; must be >= start_date (server mirrors
//                  this via a model_validator for defense-in-depth)
//   - status:      'active' | 'completed' | 'abandoned' (server default 'active')
//
// Status in the CREATE form is NOT surfaced in the UI — it always ships as
// 'active'. That matches ADR-018's pattern of keeping FSM transitions in
// dedicated controls (StatusTransitionButtons, Phase 5) instead of hiding
// them in a free-form select.

import { z } from 'zod';

export const CHALLENGE_STATUSES = [
  'active',
  'completed',
  'abandoned',
] as const;

export type ChallengeStatus = (typeof CHALLENGE_STATUSES)[number];

// Matches server's `Format: date` — YYYY-MM-DD. The <input type="date"> in
// the form already produces this shape so we just validate the literal.
const isoDateRegex = /^\d{4}-\d{2}-\d{2}$/;

export const challengeCreateSchema = z
  .object({
    name: z
      .string()
      .trim()
      .min(1, 'Name is required')
      .max(255, 'Name must be 255 characters or fewer'),
    description: z
      .string()
      .trim()
      .max(1024, 'Description must be 1024 characters or fewer')
      .optional(),
    total_days: z
      .number({ message: 'Total days must be a number' })
      .int('Total days must be a whole number')
      .gt(0, 'Total days must be greater than 0'),
    start_date: z
      .string()
      .regex(isoDateRegex, 'Start date must be a valid date'),
    end_date: z
      .string()
      .regex(isoDateRegex, 'End date must be a valid date')
      .optional(),
    // No `.default()` here — defaults live in the form's `defaultValues` so
    // RHF's input/output generics stay aligned under zodResolver v5. See
    // lib/schemas/template.ts for the full rationale.
    status: z.enum(CHALLENGE_STATUSES).optional(),
  })
  .refine(
    (data) => !data.end_date || data.end_date >= data.start_date,
    {
      path: ['end_date'],
      message: 'End date must be on or after start date',
    },
  );

export type ChallengeCreateInput = z.infer<typeof challengeCreateSchema>;

// Update schema — every metadata field optional. Bounds mirror create so the
// user sees consistent messages when editing. The `end_date >= start_date`
// refine still holds when BOTH are supplied. Status is intentionally absent:
// transitions go through the dedicated StatusTransitionButtons (see #286),
// not the metadata form.
//
// Same `.default()` ban as the create schema: defaults live in the form's
// `defaultValues` derived from the challenge prop.
export const challengeUpdateSchema = z
  .object({
    name: z
      .string()
      .trim()
      .min(1, 'Name is required')
      .max(255, 'Name must be 255 characters or fewer')
      .optional(),
    description: z
      .string()
      .trim()
      .max(1024, 'Description must be 1024 characters or fewer')
      .optional(),
    total_days: z
      .number({ message: 'Total days must be a number' })
      .int('Total days must be a whole number')
      .gt(0, 'Total days must be greater than 0')
      .optional(),
    start_date: z
      .string()
      .regex(isoDateRegex, 'Start date must be a valid date')
      .optional(),
    end_date: z
      .string()
      .regex(isoDateRegex, 'End date must be a valid date')
      .optional(),
  })
  .refine(
    (data) =>
      !data.end_date || !data.start_date || data.end_date >= data.start_date,
    {
      path: ['end_date'],
      message: 'End date must be on or after start date',
    },
  );

export type ChallengeUpdateInput = z.infer<typeof challengeUpdateSchema>;

/**
 * Compute the INCLUSIVE end date for a challenge.
 *
 * Day 1 = start_date; Day N = start_date + (N - 1) days. A 30-day
 * challenge that starts 2026-01-01 ends on 2026-01-30 (the 30th day).
 * This matches the rendered "Día N de M" pattern on the printable
 * page where Day 30 IS the last day.
 *
 * Used by CreateChallengeDialog + ChallengeMetadataForm to auto-fill
 * end_date when the user changes start_date or total_days, so the
 * three fields stay consistent without forced manual math.
 *
 * Returns `null` when inputs can't produce a valid ISO date — caller
 * should leave end_date untouched in that case.
 */
export function computeInclusiveEndDate(
  startDate: string | undefined | null,
  totalDays: number | undefined | null,
): string | null {
  if (!startDate || !totalDays || totalDays <= 0) return null;
  // Parse at local midnight to avoid timezone drift across DST or
  // when the user is several hours behind UTC. v1 treats the date as
  // naive — same posture as the rest of the form.
  const start = new Date(`${startDate}T00:00:00`);
  if (Number.isNaN(start.getTime())) return null;
  const end = new Date(start);
  end.setDate(start.getDate() + totalDays - 1);
  const y = end.getFullYear();
  const m = String(end.getMonth() + 1).padStart(2, '0');
  const d = String(end.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}
