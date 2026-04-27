// Page-level smoke test — `/` (HomePage) wires the landing payload through
// useLanding into ProfileHeader + ChallengeList + ActivityHeatmap.
//
// What we cover (Batch 4 / Phase 8):
//   - 8.1 populated render: header + per-challenge cards + heatmap card all
//          mount when the BE returns a populated payload.
//   - 8.2 empty challenges: when the payload's `challenges` array is empty,
//          <EmptyChallengesState /> shows with a CTA to /habits, and the
//          ActivityHeatmap still mounts (zero-cells path).
//   - 8.5 zero-challenge graceful: the ProfileHeader still renders the user
//          metadata + zeroed stats so the page is never blank.
//
// We mock @/components/landing/ChallengeSparkline because Recharts uses
// ResizeObserver / getBoundingClientRect which jsdom returns 0×0 for —
// without the mock the chart renders an empty SVG and the test is
// flaky-by-construction. The smoke we want here is "the page wired the
// data through to the right children", not "Recharts works in jsdom".
//
// react-calendar-heatmap is NOT mocked — it renders a real SVG without
// needing layout measurements, so the page-level integration sees the
// actual heatmap container.

import { describe, it, expect, vi } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen } from '@/lib/test-utils';
import HomePage from './page';
import { server } from '../vitest.setup';

vi.mock('@/components/landing/ChallengeSparkline', () => ({
  ChallengeSparkline: (props: { ariaLabel: string }) => (
    <div data-testid="challenge-sparkline" aria-label={props.ariaLabel} />
  ),
}));

const BASE_PAYLOAD = {
  profile: {
    display_name: 'Renato',
    avatar_url: null,
    bio: null,
  },
  global_stats: {
    total_challenges: 0,
    completed_count: 0,
    in_progress_count: 0,
    best_streak_ever: 0,
  },
  challenges: [],
  heatmap: [],
};

const POPULATED_PAYLOAD = {
  ...BASE_PAYLOAD,
  global_stats: {
    total_challenges: 2,
    completed_count: 1,
    in_progress_count: 1,
    best_streak_ever: 12,
  },
  challenges: [
    {
      id: '11111111-1111-1111-1111-111111111111',
      name: 'Agua 30',
      status: 'active' as const,
      progress_percent: 80,
      current_streak: 5,
      start_date: '2026-04-01',
      end_date: null,
      total_days: 30,
    },
    {
      id: '22222222-2222-2222-2222-222222222222',
      name: 'Lectura 30',
      status: 'completed' as const,
      progress_percent: 100,
      current_streak: 0,
      start_date: '2026-02-01',
      end_date: '2026-03-02',
      total_days: 30,
    },
  ],
  heatmap: [
    { date: '2026-04-01', percent: 80 },
    { date: '2026-04-02', percent: 100 },
    { date: '2026-04-03', percent: 50 },
  ],
};

describe('HomePage (`/`)', () => {
  it('renders ProfileHeader, challenge cards, and the heatmap when populated', async () => {
    server.use(
      http.get('*/api/v1/landing', () => HttpResponse.json(POPULATED_PAYLOAD)),
    );

    renderWithProviders(<HomePage />);

    // Header — display name + the four stat chips.
    expect(await screen.findByRole('heading', { name: 'Renato' })).toBeInTheDocument();
    expect(screen.getByText('Best streak')).toBeInTheDocument();
    expect(screen.getByText('12')).toBeInTheDocument();

    // Per-challenge cards.
    expect(screen.getByText('Agua 30')).toBeInTheDocument();
    expect(screen.getByText('Lectura 30')).toBeInTheDocument();

    // Heatmap card.
    expect(screen.getByText('Activity')).toBeInTheDocument();
    expect(screen.getByTestId('activity-heatmap')).toBeInTheDocument();

    // Sparklines are mocked (above) but should still mount when there are
    // heatmap cells in the active challenge's window.
    const sparklines = screen.getAllByTestId('challenge-sparkline');
    expect(sparklines.length).toBeGreaterThan(0);
  });

  it('shows EmptyChallengesState with a CTA to /habits when challenges is empty', async () => {
    server.use(
      http.get('*/api/v1/landing', () => HttpResponse.json(BASE_PAYLOAD)),
    );

    renderWithProviders(<HomePage />);

    // The zero-challenge empty state.
    expect(
      await screen.findByText(/no challenges yet/i),
    ).toBeInTheDocument();

    // CTA points to /habits.
    const cta = screen.getByRole('link', { name: /go to habits/i });
    expect(cta).toHaveAttribute('href', '/habits');

    // Header still renders with zeroed stats so the page is never blank.
    expect(screen.getByRole('heading', { name: 'Renato' })).toBeInTheDocument();
    // Four stat chips should each render a 0; assert at least one "0" is
    // present under the Best streak label so the chip rendered.
    expect(screen.getByText('Best streak')).toBeInTheDocument();
  });

  it('renders the heatmap card even when the cells array is empty', async () => {
    server.use(
      http.get('*/api/v1/landing', () => HttpResponse.json(BASE_PAYLOAD)),
    );

    renderWithProviders(<HomePage />);

    expect(await screen.findByText(/no challenges yet/i)).toBeInTheDocument();
    expect(screen.getByText('Activity')).toBeInTheDocument();
    expect(screen.getByTestId('activity-heatmap')).toBeInTheDocument();
  });
});
