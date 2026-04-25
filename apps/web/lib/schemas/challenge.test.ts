// Unit tests for challenge schema helpers — auto-compute end_date logic.
//
// The dialog + edit form rely on this being deterministic and timezone-stable
// (we always parse at local midnight) so the inclusive 30-day window math
// can be locked here rather than re-derived per consumer.

import { describe, expect, it } from 'vitest';

import { computeInclusiveEndDate } from './challenge';

describe('computeInclusiveEndDate', () => {
  it('returns the same day when total_days is 1', () => {
    // A 1-day challenge: Day 1 = start_date, end_date = start_date.
    expect(computeInclusiveEndDate('2026-01-01', 1)).toBe('2026-01-01');
  });

  it('returns start + 29 days for a 30-day challenge', () => {
    // Day 30 of 30 lands on start + 29 (not start + 30).
    expect(computeInclusiveEndDate('2026-01-01', 30)).toBe('2026-01-30');
  });

  it('handles month rollover correctly', () => {
    // 2 days starting on the last day of February.
    expect(computeInclusiveEndDate('2026-02-28', 2)).toBe('2026-03-01');
  });

  it('handles year rollover correctly', () => {
    // 2 days starting on Dec 31.
    expect(computeInclusiveEndDate('2026-12-31', 2)).toBe('2027-01-01');
  });

  it('returns null for empty start_date', () => {
    expect(computeInclusiveEndDate('', 30)).toBeNull();
  });

  it('returns null for null/undefined inputs', () => {
    expect(computeInclusiveEndDate(null, 30)).toBeNull();
    expect(computeInclusiveEndDate(undefined, 30)).toBeNull();
    expect(computeInclusiveEndDate('2026-01-01', null)).toBeNull();
    expect(computeInclusiveEndDate('2026-01-01', undefined)).toBeNull();
  });

  it('returns null for non-positive total_days', () => {
    expect(computeInclusiveEndDate('2026-01-01', 0)).toBeNull();
    expect(computeInclusiveEndDate('2026-01-01', -5)).toBeNull();
  });

  it('returns null for malformed start_date', () => {
    // Date constructor returns Invalid Date which we detect via isNaN.
    expect(computeInclusiveEndDate('not-a-date', 30)).toBeNull();
  });
});
