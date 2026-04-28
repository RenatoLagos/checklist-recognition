// Helpers for the per-template-item weekdays_mask feature (M10 follow-up).
//
// Bit convention (LOCKED — same as backend, see services/landing.py):
//   bit 0 = Monday … bit 6 = Sunday (matches Python's date.weekday())
//
// JavaScript's Date.getUTCDay() returns Sunday=0…Saturday=6, which is the
// OPPOSITE start-of-week convention. We add 6 mod 7 to align:
//   JS Mon=1 → Python Mon=0
//   JS Sun=0 → Python Sun=6

/** All-days mask. Items default to this when never edited. */
export const WEEKDAYS_MASK_ALL = 127;

/**
 * Return the bit position (`1 << pythonWeekday`) for the given iso date
 * string ("YYYY-MM-DD"). Parsed at UTC midnight so client timezone never
 * shifts the day.
 */
export function weekdayBitForIsoDate(isoDate: string): number {
  const date = new Date(`${isoDate}T00:00:00Z`);
  const jsDay = date.getUTCDay(); // 0=Sun … 6=Sat
  const pythonDay = (jsDay + 6) % 7; // 0=Mon … 6=Sun
  return 1 << pythonDay;
}

/**
 * True iff a TemplateItem should render on the given iso_date. Items
 * with `weekdays_mask` missing/null (legacy data) are treated as
 * all-days (127), matching the column-level default.
 */
export function itemRendersOnIsoDate(
  item: { weekdays_mask?: number | null },
  isoDate: string,
): boolean {
  const mask = item.weekdays_mask ?? WEEKDAYS_MASK_ALL;
  const bit = weekdayBitForIsoDate(isoDate);
  return (mask & bit) !== 0;
}
