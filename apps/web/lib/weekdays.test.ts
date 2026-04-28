// Unit tests for the JS-day-to-Python-weekday conversion. Critical because
// JS Date.getUTCDay() and Python date.weekday() use opposite week-start
// conventions; an off-by-one here would silently filter the wrong items.

import { describe, it, expect } from 'vitest';

import {
  WEEKDAYS_MASK_ALL,
  itemRendersOnIsoDate,
  weekdayBitForIsoDate,
} from './weekdays';

describe('weekdayBitForIsoDate', () => {
  // Anchor dates picked from a known calendar:
  //   2026-04-27  →  Monday
  //   2026-04-28  →  Tuesday
  //   2026-04-29  →  Wednesday
  //   2026-04-30  →  Thursday
  //   2026-05-01  →  Friday
  //   2026-05-02  →  Saturday
  //   2026-05-03  →  Sunday
  it('returns 1<<0 for Monday', () => {
    expect(weekdayBitForIsoDate('2026-04-27')).toBe(1 << 0);
  });
  it('returns 1<<1 for Tuesday', () => {
    expect(weekdayBitForIsoDate('2026-04-28')).toBe(1 << 1);
  });
  it('returns 1<<2 for Wednesday', () => {
    expect(weekdayBitForIsoDate('2026-04-29')).toBe(1 << 2);
  });
  it('returns 1<<3 for Thursday', () => {
    expect(weekdayBitForIsoDate('2026-04-30')).toBe(1 << 3);
  });
  it('returns 1<<4 for Friday', () => {
    expect(weekdayBitForIsoDate('2026-05-01')).toBe(1 << 4);
  });
  it('returns 1<<5 for Saturday', () => {
    expect(weekdayBitForIsoDate('2026-05-02')).toBe(1 << 5);
  });
  it('returns 1<<6 for Sunday', () => {
    expect(weekdayBitForIsoDate('2026-05-03')).toBe(1 << 6);
  });
});

describe('itemRendersOnIsoDate', () => {
  // GYM-style item: only Mon/Wed/Fri (bits 0, 2, 4 → mask 21).
  const gym = { weekdays_mask: (1 << 0) | (1 << 2) | (1 << 4) };
  // Daily item.
  const daily = { weekdays_mask: WEEKDAYS_MASK_ALL };
  // Legacy item missing the field — defaults to all-days.
  const legacy: { weekdays_mask?: number | null } = {};

  it('renders GYM on Monday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-04-27')).toBe(true);
  });
  it('does NOT render GYM on Tuesday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-04-28')).toBe(false);
  });
  it('renders GYM on Wednesday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-04-29')).toBe(true);
  });
  it('does NOT render GYM on Thursday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-04-30')).toBe(false);
  });
  it('renders GYM on Friday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-05-01')).toBe(true);
  });
  it('does NOT render GYM on Saturday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-05-02')).toBe(false);
  });
  it('does NOT render GYM on Sunday', () => {
    expect(itemRendersOnIsoDate(gym, '2026-05-03')).toBe(false);
  });

  it('renders daily item on every weekday', () => {
    for (const d of [
      '2026-04-27',
      '2026-04-28',
      '2026-04-29',
      '2026-04-30',
      '2026-05-01',
      '2026-05-02',
      '2026-05-03',
    ]) {
      expect(itemRendersOnIsoDate(daily, d)).toBe(true);
    }
  });

  it('treats legacy item (missing weekdays_mask) as all-days', () => {
    expect(itemRendersOnIsoDate(legacy, '2026-04-27')).toBe(true);
    expect(itemRendersOnIsoDate(legacy, '2026-05-03')).toBe(true);
  });
});
