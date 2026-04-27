// ChallengeSparkline — tiny Recharts line chart of a challenge's per-day
// percent inside its [start_date, min(today, end_date)] window.
//
// Why client-only:
//   Recharts' `ResponsiveContainer` measures the parent DOM at first render.
//   Without `'use client'`, Next 15 tries to render Recharts on the server,
//   the container can't measure anything, and the chart silently collapses
//   to 0px. This component is intentionally a client island so it never
//   ships to the SSR pass.
//
// Why we derive from the global heatmap (not a per-challenge field):
//   The Batch 4 wire contract on `apps/api/daymark_api/schemas/landing.py`
//   ships ONE `heatmap[]` envelope per response — there is no
//   `challenges[].sparkline` field on the BE today. Adding one would be a
//   schema + service refactor (not the minimal per-task scope). We instead
//   derive the per-challenge sparkline series client-side: filter
//   `heatmap[]` to the challenge's window, sort ascending by date. Days
//   with no data (challenge skipped) are simply absent — the line skips
//   those points. This is consistent with the "decorative percentage"
//   doctrine in `milestones/m10-profile-landing/habit-rules-final`.
//
// What we render:
//   - 40px-tall ResponsiveContainer line chart
//   - No axes, no grid, no tooltip — minimal trend surface
//   - Stroke color cued by the challenge's overall progress: ≥70% (good
//     band) renders the primary token; <70% renders the muted token. This
//     matches `STREAK_THRESHOLD_PERCENT = 70` from the FINAL habit rules.
//   - Empty (zero points) → renders nothing visible (collapses to a
//     spacer); callers that need a fallback should branch on data length
//     before mounting this component.

'use client';

import { LineChart, Line, ResponsiveContainer, YAxis } from 'recharts';

import type { HeatmapCell } from '@/lib/schemas/landing';

const GOOD_BAND_THRESHOLD = 70;

type Props = {
  /**
   * Per-day percent points for this challenge's window. The component does
   * NOT slice or sort — callers are expected to pass the already-windowed
   * series (`deriveChallengeSparklineSeries` in the parent does this).
   */
  data: ReadonlyArray<HeatmapCell>;
  /**
   * The challenge's overall `progress_percent` from the BE. Used only to
   * pick the stroke color (good band vs muted). Decoupled from the per-day
   * series so the color cue stays stable even if a single day is below
   * threshold.
   */
  progressPercent: number;
  /**
   * a11y label for the SVG. Recharts wraps the line chart in a `<svg>`; we
   * pass-through an aria-label so screen readers announce something
   * meaningful instead of "graphic".
   */
  ariaLabel: string;
};

export function ChallengeSparkline({ data, progressPercent, ariaLabel }: Props) {
  // Empty window → render nothing. Callers (LandingChallengeCard) already
  // gate on data.length to decide whether to mount this component, but we
  // belt-and-suspenders here so a misbehaving parent doesn't crash the page.
  if (data.length === 0) {
    return null;
  }

  // Strip down to the shape Recharts expects ({ date, percent }) — Zod-parsed
  // HeatmapCell already matches, but spreading a plain copy lets Recharts
  // memoize without choking on Zod's frozen objects.
  const points = data.map((cell) => ({
    date: cell.date,
    percent: cell.percent,
  }));

  const inGoodBand = progressPercent >= GOOD_BAND_THRESHOLD;
  const strokeColor = inGoodBand
    ? 'hsl(var(--primary))'
    : 'hsl(var(--muted-foreground))';

  return (
    <div
      className="h-10 w-full"
      role="img"
      aria-label={ariaLabel}
      data-testid="challenge-sparkline"
    >
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 2, right: 2, bottom: 2, left: 2 }}>
          {/*
            Hidden YAxis pinned to [0, 100] so the line scale is comparable
            across challenges (a challenge averaging 30% should look
            visibly lower than one averaging 80%, not the same auto-scaled
            shape). hide=true keeps the actual axis off the canvas.
          */}
          <YAxis hide domain={[0, 100]} />
          <Line
            type="monotone"
            dataKey="percent"
            stroke={strokeColor}
            strokeWidth={1.5}
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
