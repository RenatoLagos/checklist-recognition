// Frontend-owned date formatters (post-M10 follow-up).
//
// `formatPageDateTitle` produces the human-readable title shown on every
// page card and the page detail header. The format is locked at:
//
//     "Friday 1 may 2026"
//
// (weekday in English, day-numeric without leading zero, month-abbr LOWERCASE,
// year-numeric, single space separators, NO comma after the weekday).
//
// Why a per-call formatter and not a module-level singleton:
//   ICU and node-icu emit subtly different separators (`en-GB` injects a
//   COMMA after the weekday: "Friday, 1 May 2026"). Using `formatToParts`
//   lets us reconstruct the token from its semantic parts, dropping every
//   ICU-emitted literal so the output is stable across browsers and the
//   Vitest jsdom runtime.
//
// `timeZone: 'UTC'` is critical: `iso_date` arrives as "YYYY-MM-DD" — a
// LOCAL-naive date. Parsing it as `new Date('YYYY-MM-DD')` would treat it
// as UTC midnight and shift the day depending on the host's offset.
// Pinning the formatter to UTC keeps the day stable everywhere.

/**
 * Format an ISO date string ("YYYY-MM-DD") as
 * `"<Weekday> <day> <mon> <year>"`, e.g. `"Friday 1 may 2026"`.
 *
 * Returns the input verbatim when the input is not a valid YYYY-MM-DD
 * date. The formatter is forced to `en-GB` regardless of the host
 * locale so a Spanish OS does not silently localize the title.
 */
export function formatPageDateTitle(isoDate: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(isoDate)) return isoDate;

  // Append T00:00:00Z so the constructor parses the ISO date as UTC,
  // not as the host's local timezone (which would shift the day for
  // non-UTC hosts).
  const date = new Date(`${isoDate}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return isoDate;

  const fmt = new Intl.DateTimeFormat('en-GB', {
    weekday: 'long',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
  const parts = fmt.formatToParts(date);
  const part = (type: Intl.DateTimeFormatPartTypes): string => {
    const found = parts.find((p) => p.type === type);
    return found ? found.value : '';
  };

  const weekday = part('weekday');
  const day = part('day');
  const month = part('month').toLowerCase();
  const year = part('year');
  return `${weekday} ${day} ${month} ${year}`;
}
