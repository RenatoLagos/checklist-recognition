// WeekdayToggleRow — 7-button row for editing a TemplateItem's weekdays_mask.
//
// Bit convention (LOCKED — matches the server):
//   bit 0 = Monday (L)
//   bit 1 = Tuesday (M)
//   bit 2 = Wednesday (M)
//   bit 3 = Thursday (J)
//   bit 4 = Friday (V)
//   bit 5 = Saturday (S)
//   bit 6 = Sunday (D)
//
// The labels (`L M M J V S D`) match the Rioplatense Spanish day-name
// initials: Lunes, Martes, Miércoles, Jueves, Viernes, Sábado, Domingo.
// Two of them collide on the letter "M"; the `aria-label` carries the
// full day name so screen readers and accessibility tooling see the
// unambiguous label.
//
// Visual contract:
//   - All seven buttons render in a horizontal row.
//   - "Active" buttons (their bit is set in `value`) carry the
//     `default` variant + `aria-pressed="true"` styling.
//   - "Inactive" buttons carry `outline` + `aria-pressed="false"`.
//   - All-on (default 127) means every button is visually active.
//
// State contract:
//   - The row is fully controlled — pass `value` (the integer mask)
//     and `onChange` (gets the new mask on each toggle).
//   - The row never owns any state; the parent decides where the
//     mask lives (RHF field, useState, etc.).

'use client';

import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

type WeekdaySpec = {
  /** Bit position (0..6); bit 0 = Monday per Python's
   * `datetime.date.weekday()`. Used as the React key + the bit shift. */
  bit: number;
  /** Single-letter Spanish initial rendered on the button face. */
  label: string;
  /** Full day name. Used as `aria-label` so screen readers see
   * "Lunes" instead of just "L". */
  fullName: string;
};

const WEEKDAYS: readonly WeekdaySpec[] = [
  { bit: 0, label: 'L', fullName: 'Lunes' },
  { bit: 1, label: 'M', fullName: 'Martes' },
  { bit: 2, label: 'M', fullName: 'Miércoles' },
  { bit: 3, label: 'J', fullName: 'Jueves' },
  { bit: 4, label: 'V', fullName: 'Viernes' },
  { bit: 5, label: 'S', fullName: 'Sábado' },
  { bit: 6, label: 'D', fullName: 'Domingo' },
];

export type WeekdayToggleRowProps = {
  /** Current 7-bit mask; bit 0 = Monday … bit 6 = Sunday.
   * Range: [0, 127]. 127 = every day on (default). */
  value: number;
  /** Called with the new mask after a button toggle. */
  onChange: (mask: number) => void;
  /** Disable every toggle (e.g. while a parent submit is pending). */
  disabled?: boolean;
  /** Extra classes for the wrapping `<div>`. */
  className?: string;
  /** Stable id used to disambiguate per-row labels (so two rows on
   * the same page don't share `aria-labelledby`). */
  idPrefix?: string;
};

/**
 * Render the 7-day toggle row. All buttons are `type="button"` so the
 * row never accidentally submits a parent form when the user clicks
 * a toggle (the per-row form in TemplateItemRow uses an explicit Save
 * button — toggles must NOT replace it).
 */
export function WeekdayToggleRow({
  value,
  onChange,
  disabled = false,
  className,
  idPrefix,
}: WeekdayToggleRowProps) {
  return (
    <div
      className={cn('flex flex-wrap gap-1', className)}
      role="group"
      aria-label="Días de la semana"
    >
      {WEEKDAYS.map(({ bit, label, fullName }) => {
        const bitValue = 1 << bit;
        const isActive = (value & bitValue) !== 0;
        const id = idPrefix
          ? `${idPrefix}-weekday-${bit}`
          : `weekday-${bit}`;
        return (
          <Button
            key={bit}
            id={id}
            type="button"
            size="sm"
            variant={isActive ? 'default' : 'outline'}
            aria-pressed={isActive}
            aria-label={fullName}
            title={fullName}
            disabled={disabled}
            // ToggleGroup-style: clicking flips this bit only — every
            // other bit stays exactly where it was. ``mask ^ bitValue``
            // sets the bit when it was 0 and clears it when it was 1.
            onClick={() => onChange(value ^ bitValue)}
            className={cn(
              'min-w-8 px-2',
              // The default variant already inverts colors when
              // active; the outline variant softens the inactive
              // state so the row doesn't read as a wall of buttons.
              !isActive && 'text-muted-foreground',
            )}
          >
            <span aria-hidden>{label}</span>
          </Button>
        );
      })}
    </div>
  );
}

export { WEEKDAYS as WEEKDAY_SPECS };
