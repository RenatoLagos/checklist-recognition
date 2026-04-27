// Component test — LandingChallengeCard.
//
// Asserts:
//   1. Renders name, status badge, progress, "Day N of total_days", date range.
//   2. Active challenge with current_streak > 0 → streak chip is visible.
//   3. Active challenge with current_streak === 0 → streak chip hidden.
//   4. Terminal status (completed / abandoned) → streak chip hidden even if
//      current_streak somehow > 0 (defensive — BE should send 0 for these).
//   5. Sparkline mounts when heatmap is provided AND any cells fall in the
//      challenge's window.
//   6. Sparkline does NOT mount when no heatmap is passed.
//   7. Rest-day badge slot is INERT in Batch 4 — no accessible name like
//      /rest day/i should be on the page (deferral guardrail).
//
// Why we mock 'recharts': the lib renders into a `ResponsiveContainer`
// that measures DOM sizes via ResizeObserver / getBoundingClientRect.
// jsdom returns 0×0 for both, which makes recharts silently render an
// empty SVG. Mocking the whole module to a stub `<div data-testid>` lets
// us assert "the sparkline mounted" without coupling the test to the
// chart library's internal output.

import { describe, it, expect, vi } from 'vitest';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { LandingChallengeCard } from './LandingChallengeCard';
import type {
  ChallengeCard as ChallengeCardData,
  HeatmapCell,
} from '@/lib/schemas/landing';

vi.mock('@/components/landing/ChallengeSparkline', () => ({
  ChallengeSparkline: (props: { ariaLabel: string }) => (
    <div data-testid="challenge-sparkline" aria-label={props.ariaLabel} />
  ),
}));

const ACTIVE_CHALLENGE: ChallengeCardData = {
  id: '11111111-1111-1111-1111-111111111111',
  name: 'Agua 30',
  status: 'active',
  progress_percent: 80,
  current_streak: 5,
  start_date: '2026-04-01',
  end_date: null,
  total_days: 30,
};

describe('LandingChallengeCard', () => {
  it('renders name, status badge, and progress label', () => {
    renderWithProviders(<LandingChallengeCard challenge={ACTIVE_CHALLENGE} />);
    expect(screen.getByText('Agua 30')).toBeInTheDocument();
    expect(screen.getByText(/80% good days/)).toBeInTheDocument();
    expect(screen.getByText(/Day \d+ of 30/)).toBeInTheDocument();
    expect(screen.getByText(/2026-04-01 → ongoing/)).toBeInTheDocument();
  });

  it('shows the streak chip for active challenges with a positive streak', () => {
    renderWithProviders(<LandingChallengeCard challenge={ACTIVE_CHALLENGE} />);
    expect(screen.getByText(/5-day streak/)).toBeInTheDocument();
  });

  it('hides the streak chip when current_streak is 0', () => {
    renderWithProviders(
      <LandingChallengeCard
        challenge={{ ...ACTIVE_CHALLENGE, current_streak: 0 }}
      />,
    );
    expect(screen.queryByText(/streak/)).not.toBeInTheDocument();
  });

  it('hides the streak chip for completed challenges', () => {
    renderWithProviders(
      <LandingChallengeCard
        challenge={{
          ...ACTIVE_CHALLENGE,
          status: 'completed',
          current_streak: 7,
          end_date: '2026-04-30',
        }}
      />,
    );
    expect(screen.queryByText(/7-day streak/)).not.toBeInTheDocument();
  });

  it('mounts the sparkline when heatmap cells fall in the challenge window', () => {
    const heatmap: HeatmapCell[] = [
      { date: '2026-04-02', percent: 75 },
      { date: '2026-04-03', percent: 100 },
      { date: '2026-04-04', percent: 50 },
    ];
    renderWithProviders(
      <LandingChallengeCard challenge={ACTIVE_CHALLENGE} heatmap={heatmap} />,
    );
    expect(screen.getByTestId('challenge-sparkline')).toBeInTheDocument();
  });

  it('does NOT mount the sparkline when no heatmap is passed', () => {
    renderWithProviders(<LandingChallengeCard challenge={ACTIVE_CHALLENGE} />);
    expect(screen.queryByTestId('challenge-sparkline')).not.toBeInTheDocument();
  });

  it('does NOT mount the sparkline when no cells fall in the challenge window', () => {
    // All cells predate the challenge — sparkline series is empty.
    const heatmap: HeatmapCell[] = [
      { date: '2026-01-01', percent: 100 },
      { date: '2026-02-15', percent: 80 },
    ];
    renderWithProviders(
      <LandingChallengeCard challenge={ACTIVE_CHALLENGE} heatmap={heatmap} />,
    );
    expect(screen.queryByTestId('challenge-sparkline')).not.toBeInTheDocument();
  });

  it('keeps the rest-day badge slot inert (Batch 4 deferral)', () => {
    // No element with an accessible name matching /rest day/i should exist.
    // This is a guardrail: if a future patch fabricates a rest-day pill
    // without going through the deferred-batch decision, this test fails.
    renderWithProviders(<LandingChallengeCard challenge={ACTIVE_CHALLENGE} />);
    expect(screen.queryByLabelText(/rest day/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/rest day/i)).not.toBeInTheDocument();
  });
});
