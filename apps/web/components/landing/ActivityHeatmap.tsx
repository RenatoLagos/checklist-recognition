// ActivityHeatmap — GitHub-style calendar heatmap of daily scan percentages
// (Batch 4 wires `react-calendar-heatmap` here, replacing the Batch 3
// placeholder).
//
// Why client-only:
//   `react-calendar-heatmap` renders a sized SVG that depends on its
//   container layout. It also calls into the React DOM eagerly. We keep
//   the entire component a client island so SSR doesn't try to evaluate
//   the lib in a Node context that has no real DOM.
//
// Window:
//   Default 365-day rolling window ending today. The BE clamps `window_days`
//   to [7, 730] when provided (see `useLanding`); the FE here mirrors the
//   default by computing `endDate = today` and `startDate = today - 365d`.
//   We DO NOT read window_days from props — the wire shape today is just
//   `cells: HeatmapCell[]` and the dates already tell us the window. Future
//   batches that add a 90/365/730 toggle should plumb the window through
//   props.
//
// Color scale:
//   Five buckets (matching the GitHub aesthetic) on top of the percent
//   value: empty / 0-24 / 25-49 / 50-69 / 70-89 / 90-100. The 70 boundary
//   is the locked good-day threshold from `habit-rules-final` so the
//   visual jump from "muted" to "good" lines up with the binary streak
//   classification. Color tokens are project Tailwind utility classes —
//   referenced via `classForValue`, NOT inline style — so dark/light mode
//   token swaps work out of the box.
//
// Empty days (omitted from the BE payload) render as `color-empty` — the
// library's default for cells with no value.

'use client';

import CalendarHeatmap from 'react-calendar-heatmap';

import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { HeatmapCell } from '@/lib/schemas/landing';

type Props = {
  cells: ReadonlyArray<HeatmapCell>;
};

const WINDOW_DAYS = 365;

/**
 * Bucket a percent (0-100) into one of six color tiers. The split aligns
 * with `STREAK_THRESHOLD_PERCENT = 70` from the FINAL habit rules — values
 * at or above 70 land in the "good" bands.
 */
function classForPercent(percent: number): string {
  if (percent >= 90) return 'color-scale-5';
  if (percent >= 70) return 'color-scale-4';
  if (percent >= 50) return 'color-scale-3';
  if (percent >= 25) return 'color-scale-2';
  if (percent > 0) return 'color-scale-1';
  return 'color-empty';
}

export function ActivityHeatmap({ cells }: Props) {
  // Compute window bounds. We use `today` rather than reading from the
  // payload because the BE may emit zero cells (a user who hasn't scanned
  // anything in the window) and we still want the grid to render.
  const today = new Date();
  const startDate = new Date(today);
  startDate.setDate(startDate.getDate() - WINDOW_DAYS);

  // Pre-index cells by date for O(1) lookups inside `classForValue` /
  // `titleForValue`. The lib calls these for EVERY cell in the rendered
  // window (~365 cells) on each render — without an index it's O(n) per
  // call, O(n²) per render.
  const byDate = new Map<string, HeatmapCell>();
  for (const cell of cells) {
    byDate.set(cell.date, cell);
  }

  // The lib expects values with a `date` property. We keep the whole cell
  // so `classForValue` and `titleForValue` can access `percent` through
  // the value object (avoids re-looking-up via byDate inside the
  // callback — the lib already passes the value back to us).
  const values = cells.map((cell) => ({
    date: cell.date,
    percent: cell.percent,
  }));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Activity</CardTitle>
      </CardHeader>
      <CardContent>
        <div
          className="landing-heatmap"
          data-testid="activity-heatmap"
          role="img"
          aria-label={`Activity heatmap: ${cells.length} day${cells.length === 1 ? '' : 's'} with scans in the last ${WINDOW_DAYS} days`}
        >
          <CalendarHeatmap
            startDate={startDate}
            endDate={today}
            values={values}
            classForValue={(value) => {
              if (!value || typeof value === 'string' || typeof value === 'number') {
                return 'color-empty';
              }
              const percent = (value as { percent?: number }).percent;
              return typeof percent === 'number'
                ? classForPercent(percent)
                : 'color-empty';
            }}
            titleForValue={(value) => {
              if (!value || typeof value === 'string' || typeof value === 'number') {
                return 'No activity';
              }
              const v = value as { date?: string; percent?: number };
              if (!v.date) return 'No activity';
              return `${v.date}: ${v.percent ?? 0}%`;
            }}
            showWeekdayLabels={false}
            gutterSize={2}
          />
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          {cells.length} day{cells.length === 1 ? '' : 's'} with activity in
          the last {WINDOW_DAYS} days.
        </p>
      </CardContent>
    </Card>
  );
}
