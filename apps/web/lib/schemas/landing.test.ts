// Unit tests — landing Zod schema parses the BE wire shape.
//
// Anti-bit-rot test: every shape change in
// `apps/api/daymark_api/schemas/landing.py` should produce a parse error
// here that gets caught in CI before the FE silently renders `undefined`.

import { describe, expect, it } from 'vitest';

import { landingResponseSchema } from './landing';

const VALID_PAYLOAD = {
  profile: {
    display_name: 'Renato',
    avatar_url: null,
    bio: null,
  },
  global_stats: {
    total_challenges: 3,
    completed_count: 1,
    in_progress_count: 1,
    best_streak_ever: 12,
  },
  challenges: [
    {
      id: '0190d1a0-0000-7000-a000-000000000001',
      name: 'Agua 30 días',
      status: 'active',
      progress_percent: 75,
      current_streak: 4,
      start_date: '2026-04-01',
      end_date: null,
      total_days: 30,
    },
    {
      id: '0190d1a0-0000-7000-a000-000000000002',
      name: 'Lectura 30',
      status: 'completed',
      progress_percent: 100,
      current_streak: 0,
      start_date: '2026-02-01',
      end_date: '2026-03-02',
      total_days: 30,
    },
  ],
  heatmap: [
    { date: '2026-04-15', percent: 70 },
    { date: '2026-04-16', percent: 100 },
  ],
};

describe('landingResponseSchema', () => {
  it('parses a well-formed BE payload end-to-end', () => {
    const parsed = landingResponseSchema.parse(VALID_PAYLOAD);
    expect(parsed.profile.display_name).toBe('Renato');
    expect(parsed.challenges).toHaveLength(2);
    expect(parsed.heatmap[0]?.percent).toBe(70);
  });

  it('accepts profile.avatar_url and profile.bio as null', () => {
    const parsed = landingResponseSchema.parse(VALID_PAYLOAD);
    expect(parsed.profile.avatar_url).toBeNull();
    expect(parsed.profile.bio).toBeNull();
  });

  it('rejects negative progress_percent', () => {
    const bad = structuredClone(VALID_PAYLOAD);
    // -1 is type-valid (number) but Zod's gte(0) rejects it at runtime.
    bad.challenges[0]!.progress_percent = -1;
    expect(() => landingResponseSchema.parse(bad)).toThrow();
  });

  it('rejects progress_percent > 100', () => {
    const bad = structuredClone(VALID_PAYLOAD);
    bad.challenges[0]!.progress_percent = 150;
    expect(() => landingResponseSchema.parse(bad)).toThrow();
  });

  it('rejects unknown challenge status values', () => {
    const bad = structuredClone(VALID_PAYLOAD);
    // Casting through unknown so we can write a non-enum string for the
    // runtime test without TS rejecting the literal up-front.
    (bad.challenges[0] as unknown as { status: string }).status = 'paused';
    expect(() => landingResponseSchema.parse(bad)).toThrow();
  });

  it('rejects malformed start_date', () => {
    const bad = structuredClone(VALID_PAYLOAD);
    bad.challenges[0]!.start_date = '04/01/2026';
    expect(() => landingResponseSchema.parse(bad)).toThrow();
  });

  it('rejects negative best_streak_ever', () => {
    const bad = structuredClone(VALID_PAYLOAD);
    bad.global_stats.best_streak_ever = -3;
    expect(() => landingResponseSchema.parse(bad)).toThrow();
  });

  it('accepts an empty challenges array', () => {
    const empty = { ...VALID_PAYLOAD, challenges: [], heatmap: [] };
    const parsed = landingResponseSchema.parse(empty);
    expect(parsed.challenges).toEqual([]);
    expect(parsed.heatmap).toEqual([]);
  });
});
