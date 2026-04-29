// Unit tests for the Quick Scan auto-confirm decision helper.
//
// We test the behavior, not the threshold value: each test passes its own
// threshold via the second argument so we don't have to update the test
// when we tune the constant.

import { describe, it, expect } from 'vitest';

import {
  QUICK_SCAN_CONFIDENCE_THRESHOLD,
  buildAutoConfirmValues,
  shouldAutoConfirm,
} from './scanConfidence';

describe('shouldAutoConfirm', () => {
  it('returns true when every item is above the threshold', () => {
    const rawCv = {
      'item-1': { value: 'filled', confidence: 0.92 },
      'item-2': { value: 'empty', confidence: 0.88 },
      'item-3': { value: 'filled', confidence: 0.99 },
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(true);
  });

  it('returns false when ANY item is below the threshold', () => {
    const rawCv = {
      'item-1': { value: 'filled', confidence: 0.92 },
      'item-2': { value: 'filled', confidence: 0.7 }, // below
      'item-3': { value: 'empty', confidence: 0.95 },
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(false);
  });

  it('returns false when raw_cv is null', () => {
    expect(shouldAutoConfirm(null)).toBe(false);
  });

  it('returns false when raw_cv is undefined', () => {
    expect(shouldAutoConfirm(undefined)).toBe(false);
  });

  it('returns false when raw_cv is empty (no items detected)', () => {
    expect(shouldAutoConfirm({}, 0.5)).toBe(false);
  });

  it('returns false when ANY item is flagged ambiguous, even if confidence is high', () => {
    const rawCv = {
      'item-1': { value: 'filled', confidence: 0.95 },
      // High confidence but pipeline itself flagged uncertainty.
      'item-2': { value: 'ambiguous', confidence: 0.99 },
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(false);
  });

  it('returns false when an entry is missing the confidence field', () => {
    const rawCv = {
      'item-1': { value: 'filled', confidence: 0.95 },
      'item-2': { value: 'filled' }, // no confidence
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(false);
  });

  it('returns false when confidence is non-numeric', () => {
    const rawCv = {
      'item-1': { value: 'filled', confidence: 'high' as unknown as number },
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(false);
  });

  it('uses the default threshold when none is provided', () => {
    // exactly at threshold should pass (>= comparison).
    const exactly = {
      'item-1': {
        value: 'filled',
        confidence: QUICK_SCAN_CONFIDENCE_THRESHOLD,
      },
    };
    expect(shouldAutoConfirm(exactly)).toBe(true);

    // just below default threshold should fail.
    const below = {
      'item-1': {
        value: 'filled',
        confidence: QUICK_SCAN_CONFIDENCE_THRESHOLD - 0.01,
      },
    };
    expect(shouldAutoConfirm(below)).toBe(false);
  });

  it('handles a mix of filled / empty values correctly (both auto-confirmable)', () => {
    const rawCv = {
      'a': { value: 'filled', confidence: 0.9 },
      'b': { value: 'empty', confidence: 0.9 },
      'c': { value: 'filled', confidence: 0.9 },
    };
    expect(shouldAutoConfirm(rawCv, 0.85)).toBe(true);
  });
});

describe('buildAutoConfirmValues', () => {
  it('maps filled → true, empty → false', () => {
    const rawCv = {
      'a': { value: 'filled', confidence: 0.9 },
      'b': { value: 'empty', confidence: 0.9 },
    };
    const values = buildAutoConfirmValues(rawCv);
    // Order is not guaranteed by Object.entries on a plain object literal
    // in spec terms (insertion order in practice for string keys), but
    // we sort by key to make the assertion robust.
    const sorted = [...values].sort((x, y) =>
      x.template_item_id.localeCompare(y.template_item_id),
    );
    expect(sorted).toEqual([
      { template_item_id: 'a', value_bool: true },
      { template_item_id: 'b', value_bool: false },
    ]);
  });

  it('treats ambiguous as not-filled (false)', () => {
    const rawCv = {
      'a': { value: 'ambiguous', confidence: 0.9 },
    };
    expect(buildAutoConfirmValues(rawCv)).toEqual([
      { template_item_id: 'a', value_bool: false },
    ]);
  });

  it('returns [] for null / undefined / empty', () => {
    expect(buildAutoConfirmValues(null)).toEqual([]);
    expect(buildAutoConfirmValues(undefined)).toEqual([]);
    expect(buildAutoConfirmValues({})).toEqual([]);
  });

  it('skips malformed entries (non-object values)', () => {
    const rawCv = {
      'a': { value: 'filled', confidence: 0.9 },
      'b': 'oops' as unknown,
    } as Record<string, unknown>;
    const values = buildAutoConfirmValues(rawCv);
    expect(values).toEqual([
      { template_item_id: 'a', value_bool: true },
    ]);
  });
});
