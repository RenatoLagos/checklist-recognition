// LandingChallengeCard — one row in the per-challenge list on the home page.
//
// Distinct from the master-list `ChallengeCard` in
// `components/challenges/`: this card consumes the aggregated `ChallengeCard`
// shape from the M10 landing payload (status / progress_percent /
// current_streak / total_days), not a raw `ChallengeRead`.
//
// What we surface:
//   - Name (CardTitle, link to /challenges/{id} for keyboard-first deep-dive)
//   - ChallengeStatusBadge (reused from master list — single source of truth
//     for status colors / labels / icons)
//   - Progress bar — `progress_percent` from the BE, computed as
//     `good_days_count / elapsed_days_count` per `habit-rules-final` (NOT a
//     micro-average). Includes a numeric label so screen readers and
//     non-color users can read the value.
//   - Current streak chip — only rendered when status === 'active' (per the
//     locked rule; terminal statuses always serialize as 0 and we hide the
//     chip in that case to avoid "Streak: 0" noise).
//   - Date range — start_date → end_date, or "ongoing" when end_date is null
//     (active challenge that hasn't reached its terminal day yet).
//   - "Day N of total_days" — gives the user the where-am-I-in-this-challenge
//     anchor without forcing a click into the detail page.
//   - Rest-day badge — surfaces when the BE-computed
//     `recent_rest_days` list on `ChallengeCardOut` is non-empty AND
//     the challenge is `active`. The badge says "Rest day" (singular)
//     and uses a muted / non-error color because it is a POSITIVE
//     signal: the streak survived a slip thanks to the two-day rule.
//     V1 deliberately hides count and dates — the chip is an
//     indicator, not a slip log. See engram topic
//     `sdd/followups/landing-rest-day-chip`.
//
// Sparkline (Batch 4): tiny Recharts line chart of the challenge's per-day
// percent within `[start_date, min(today, end_date)]`. The series is
// derived client-side from the global `heatmap[]` payload — see
// `deriveChallengeSparklineSeries` below — because the BE does NOT
// currently ship a per-challenge sparkline field on `ChallengeCardOut`.
// Documented as a discrepancy in the Batch 4 engram observation.

import Link from 'next/link';

import { ChallengeSparkline } from '@/components/landing/ChallengeSparkline';
import { ChallengeStatusBadge } from '@/components/challenges/ChallengeStatusBadge';
import { Badge } from '@/components/ui/badge';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import type {
  ChallengeCard as ChallengeCardData,
  HeatmapCell,
} from '@/lib/schemas/landing';

type Props = {
  challenge: ChallengeCardData;
  /**
   * The full landing-payload heatmap. The card slices it to the challenge's
   * date window to feed the sparkline. Optional so existing callers (and
   * tests) that only render the card without the chart still type-check.
   */
  heatmap?: ReadonlyArray<HeatmapCell>;
};

/**
 * Filter the global heatmap to the cells that fall inside this challenge's
 * window (`[start_date, min(today, end_date)]`) and return them sorted by
 * date ascending.
 *
 * Why this lives here (not in `lib/`):
 *   It's a one-shot view-model transform: only LandingChallengeCard
 *   consumes it, only to feed the sparkline. Promoting it to `lib/` would
 *   imply reuse that doesn't exist yet. If a second consumer appears,
 *   refactor it then.
 *
 * The string-compare on ISO dates is correct because YYYY-MM-DD sorts
 * lexicographically the same as chronologically.
 */
export function deriveChallengeSparklineSeries(
  challenge: ChallengeCardData,
  heatmap: ReadonlyArray<HeatmapCell>,
): HeatmapCell[] {
  const today = new Date().toISOString().slice(0, 10);
  const upperBound = challenge.end_date ?? today;
  const filtered = heatmap.filter(
    (cell) =>
      cell.date >= challenge.start_date && cell.date <= upperBound,
  );
  // The BE already sorts heatmap ascending, but we don't trust transitive
  // ordering across slices — re-sort defensively. O(n log n) on at most
  // ~365 cells is free.
  return [...filtered].sort((a, b) => a.date.localeCompare(b.date));
}

function formatDate(iso: string): string {
  // Server returns ISO-8601 (YYYY-MM-DD). We render the literal — the
  // master-list `ChallengeCard` does the same; locale formatting can come
  // later via Intl. Keeping the same shape avoids SSR/CSR locale drift.
  return iso;
}

function formatRange(start: string, end: string | null): string {
  return end
    ? `${formatDate(start)} → ${formatDate(end)}`
    : `${formatDate(start)} → ongoing`;
}

/**
 * Day-N-of-total computation. The BE doesn't ship a "current day" counter
 * on the landing payload because it's a derivative of `start_date` +
 * "today"; we compute it client-side, clamping to [1, total_days] so a
 * future-dated challenge or a freshly created one never shows "Day 0" or
 * a negative number. Returns the integer day number in [1, total_days].
 */
function computeCurrentDay(startDate: string, totalDays: number): number {
  const start = new Date(`${startDate}T00:00:00`);
  if (Number.isNaN(start.getTime())) return 1;
  const today = new Date();
  // Diff in days, rounded UP from milliseconds. Day 1 = start_date itself
  // (so on the start day, we want "Day 1", not "Day 0").
  const ms = today.getTime() - start.getTime();
  const days = Math.floor(ms / 86_400_000) + 1;
  if (days < 1) return 1;
  if (days > totalDays) return totalDays;
  return days;
}

export function LandingChallengeCard({ challenge, heatmap }: Props) {
  const isActive = challenge.status === 'active';
  const currentDay = computeCurrentDay(
    challenge.start_date,
    challenge.total_days,
  );

  // Slice the global heatmap to this challenge's window so the sparkline
  // shows only the days that belong to it. Empty result (e.g. brand-new
  // challenge with no scans yet) suppresses the chart entirely — see the
  // length gate below.
  const sparklineData = heatmap
    ? deriveChallengeSparklineSeries(challenge, heatmap)
    : [];

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <CardTitle className="truncate text-base">
              <Link
                href={`/challenges/${challenge.id}`}
                className="rounded outline-none transition-colors hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              >
                {challenge.name}
              </Link>
            </CardTitle>
            <CardDescription className="truncate">
              {formatRange(challenge.start_date, challenge.end_date)}
            </CardDescription>
          </div>
          <ChallengeStatusBadge status={challenge.status} />
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground">
            Day {currentDay} of {challenge.total_days}
          </span>
          <div className="flex items-center gap-2">
            {isActive && challenge.current_streak > 0 ? (
              <Badge
                variant="secondary"
                aria-label={`Current streak ${challenge.current_streak} days`}
              >
                {challenge.current_streak}-day streak
              </Badge>
            ) : null}
            {/*
              Rest-day badge — POSITIVE signal that the streak survived
              a slip via the two-day rule. Only renders for active
              challenges with at least one BE-reported forgiven gap.
              V1 hides count + dates intentionally; see header comment.
              The `outline` Badge variant gives a subtle bordered look
              (no background fill) to contrast with the filled
              `secondary` streak chip without competing with the status
              badge in the header. `aria-label="Rest day"` is the
              accessible name used by the test selector
              `queryByLabelText(/rest day/i)`.
            */}
            {isActive && challenge.recent_rest_days.length > 0 ? (
              <Badge
                variant="outline"
                aria-label="Rest day"
                className="text-muted-foreground"
              >
                Rest day
              </Badge>
            ) : null}
          </div>
        </div>

        <div className="flex flex-col gap-1">
          <div
            className="h-2 w-full overflow-hidden rounded-full bg-muted"
            role="progressbar"
            aria-valuenow={challenge.progress_percent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={`Progress ${challenge.progress_percent}%`}
          >
            <div
              className="h-full bg-primary transition-all"
              style={{ width: `${challenge.progress_percent}%` }}
            />
          </div>
          <span className="text-xs text-muted-foreground tabular-nums">
            {challenge.progress_percent}% good days
          </span>
        </div>

        {sparklineData.length > 0 ? (
          <ChallengeSparkline
            data={sparklineData}
            progressPercent={challenge.progress_percent}
            ariaLabel={`Trend of ${challenge.name} per-day percent over the last ${sparklineData.length} day${sparklineData.length === 1 ? '' : 's'}`}
          />
        ) : null}
      </CardContent>
    </Card>
  );
}
