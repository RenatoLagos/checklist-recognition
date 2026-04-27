// Hand-written Zod schemas for the Landing payload (M10).
//
// Why hand-written, not generated from the OpenAPI schema:
//   - The generated `lib/api/schema.ts` has not yet been regenerated for the
//     M10 `/api/v1/landing` endpoint at the time Batch 3 lands. Hand-rolling
//     the contract here keeps the FE unblocked AND gives us a runtime-validated
//     parse boundary instead of trusting the wire shape blindly.
//   - The wire contract is locked in `apps/api/daymark_api/schemas/landing.py`
//     (LandingResponse + ProfileOut + GlobalStatsOut + ChallengeCardOut +
//     HeatmapCellOut). Bounds and field nullability mirror that module
//     verbatim — see field-level comments below.
//   - Zod parses the response in `useLanding` so any drift between BE and FE
//     surfaces as a typed parse error in dev/test, not a silent React render
//     of `undefined`.
//
// Bounds mirror the server (Pydantic 2):
//   - profile.display_name:   1..255 chars (max_length=255)
//   - profile.avatar_url:     nullable string, <= 1024 chars
//   - profile.bio:            nullable string, free-form
//   - global_stats.*:         non-negative integers (ge=0)
//   - challenges[i].id:       UUID string
//   - challenges[i].name:     1..255 chars
//   - challenges[i].status:   'active' | 'completed' | 'abandoned'
//   - challenges[i].progress_percent:  int 0..100 (ge=0, le=100)
//   - challenges[i].current_streak:    int >= 0 (ge=0)
//   - challenges[i].start_date:        ISO-8601 date (YYYY-MM-DD)
//   - challenges[i].end_date:          nullable ISO-8601 date
//   - challenges[i].total_days:        int > 0
//   - challenges[i].recent_rest_days:  array of ISO-8601 dates (defaults to [])
//   - heatmap[i].date:        ISO-8601 date
//   - heatmap[i].percent:     int 0..100
//
// Reused constants:
//   - CHALLENGE_STATUSES from `./challenge.ts` so the closed set stays
//     consistent across schemas and the badge component.

import { z } from 'zod';

import { CHALLENGE_STATUSES } from '@/lib/schemas/challenge';

// Loose UUID regex (v4 or v7) — matches the project's existing pattern.
const uuidRegex =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// ISO-8601 calendar date YYYY-MM-DD — matches the project's existing pattern.
const isoDateRegex = /^\d{4}-\d{2}-\d{2}$/;

export const profileSchema = z.object({
  display_name: z.string().min(1).max(255),
  avatar_url: z.string().max(1024).nullable(),
  bio: z.string().nullable(),
});

export type Profile = z.infer<typeof profileSchema>;

export const globalStatsSchema = z.object({
  total_challenges: z.number().int().gte(0),
  completed_count: z.number().int().gte(0),
  in_progress_count: z.number().int().gte(0),
  best_streak_ever: z.number().int().gte(0),
});

export type GlobalStats = z.infer<typeof globalStatsSchema>;

export const challengeCardSchema = z.object({
  id: z.string().regex(uuidRegex),
  name: z.string().min(1).max(255),
  status: z.enum(CHALLENGE_STATUSES),
  progress_percent: z.number().int().gte(0).lte(100),
  current_streak: z.number().int().gte(0),
  start_date: z.string().regex(isoDateRegex),
  end_date: z.string().regex(isoDateRegex).nullable(),
  total_days: z.number().int().gt(0),
  // Forgiven rest days inside the active streak window. ISO-8601 date
  // strings, sorted ascending by the BE. Empty for terminal statuses.
  // The default([]) makes this field tolerant of older BE deploys
  // that haven't shipped the field yet — the FE never crashes if the
  // wire shape is one version behind.
  recent_rest_days: z.array(z.string().regex(isoDateRegex)).default([]),
});

export type ChallengeCard = z.infer<typeof challengeCardSchema>;

export const heatmapCellSchema = z.object({
  date: z.string().regex(isoDateRegex),
  percent: z.number().int().gte(0).lte(100),
});

export type HeatmapCell = z.infer<typeof heatmapCellSchema>;

export const landingResponseSchema = z.object({
  profile: profileSchema,
  global_stats: globalStatsSchema,
  challenges: z.array(challengeCardSchema),
  heatmap: z.array(heatmapCellSchema),
});

export type LandingResponse = z.infer<typeof landingResponseSchema>;
