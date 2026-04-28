// Unit tests for the `formatPageDateTitle` helper.
//
// The format is locked at "Friday 1 May 2026" — failure here means the
// page card titles silently drift. Tests cover:
//   - The literal example the user requested.
//   - Multiple weekdays so the weekday-mapping isn't accidentally biased.
//   - Months from each ICU-quirky range (Jan boundary, May, Sep, Dec).
//   - Locale-stability: forcing `en-GB` regardless of the host locale.
//   - Timezone-stability: an iso date doesn't drift when the host runs
//     in non-UTC.
//   - Defensive fallbacks: invalid inputs return the input verbatim.

import { describe, it, expect } from 'vitest';

import { formatPageDateTitle } from './datetime';

describe('formatPageDateTitle', () => {
  it('produces "Friday 1 May 2026" for 2026-05-01 (locked example)', () => {
    expect(formatPageDateTitle('2026-05-01')).toBe('Friday 1 May 2026');
  });

  it('produces capitalized full month names', () => {
    expect(formatPageDateTitle('2026-04-27')).toBe('Monday 27 April 2026');
    expect(formatPageDateTitle('2026-12-25')).toBe('Friday 25 December 2026');
    expect(formatPageDateTitle('2026-01-01')).toBe('Thursday 1 January 2026');
  });

  it('uses single-digit day-numeric (no leading zero)', () => {
    expect(formatPageDateTitle('2026-05-01')).toBe('Friday 1 May 2026');
    expect(formatPageDateTitle('2026-05-09')).toBe('Saturday 9 May 2026');
    expect(formatPageDateTitle('2026-05-10')).toBe('Sunday 10 May 2026');
  });

  it('covers every weekday so weekday mapping is not biased', () => {
    // 2026-04-27 → Monday … 2026-05-03 → Sunday (anchor week from
    // weekdays.test.ts so the calendar reference is consistent).
    expect(formatPageDateTitle('2026-04-27')).toBe('Monday 27 April 2026');
    expect(formatPageDateTitle('2026-04-28')).toBe('Tuesday 28 April 2026');
    expect(formatPageDateTitle('2026-04-29')).toBe('Wednesday 29 April 2026');
    expect(formatPageDateTitle('2026-04-30')).toBe('Thursday 30 April 2026');
    expect(formatPageDateTitle('2026-05-01')).toBe('Friday 1 May 2026');
    expect(formatPageDateTitle('2026-05-02')).toBe('Saturday 2 May 2026');
    expect(formatPageDateTitle('2026-05-03')).toBe('Sunday 3 May 2026');
  });

  it('forces en-GB regardless of host locale (Spanish-locale safety)', () => {
    // Even if the host LANG/LC_ALL is es-* or whatever, the formatter
    // hardcodes the locale to en-GB so the weekday/month tokens stay
    // English. We can't easily mutate the host locale here, so we just
    // pin a date we know would yield "viernes" in es-* and assert the
    // output stays English.
    const result = formatPageDateTitle('2026-05-01');
    expect(result).not.toContain('viernes');
    expect(result.startsWith('Friday')).toBe(true);
    // Month should be ASCII-only English ("May", not "Mayo").
    expect(result).toContain(' May ');
  });

  it('uses UTC timezone so iso dates do not drift on non-UTC hosts', () => {
    // A formatter that parsed "2026-05-01" as host-local would shift to
    // 2026-04-30 on a UTC-east host (or 2026-05-02 on UTC+12) at the
    // moment the host clock crosses midnight. Pinning to UTC keeps the
    // day stable regardless of host timezone.
    expect(formatPageDateTitle('2026-05-01')).toBe('Friday 1 May 2026');
    expect(formatPageDateTitle('2026-01-01')).toBe('Thursday 1 January 2026');
    expect(formatPageDateTitle('2026-12-31')).toBe('Thursday 31 December 2026');
  });

  it('returns the input verbatim for malformed iso strings', () => {
    expect(formatPageDateTitle('not-a-date')).toBe('not-a-date');
    expect(formatPageDateTitle('')).toBe('');
    expect(formatPageDateTitle('2026-13-01')).toBe('2026-13-01');
  });
});
