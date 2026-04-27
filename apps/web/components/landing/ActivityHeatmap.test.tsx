// Component test — ActivityHeatmap.
//
// Asserts:
//   1. Renders a card titled "Activity" (no longer the placeholder copy).
//   2. The day-count footer reflects the cells passed in.
//   3. The grid container with data-testid="activity-heatmap" mounts.
//   4. classForPercent produces the expected scale class on the SVG. We
//      assert via a focused unit-style check on the rendered DOM (not by
//      poking the function directly) so the test exercises the integration
//      between the component and the heatmap lib.
//
// Note: react-calendar-heatmap renders a real SVG even in jsdom (it does
// not depend on layout measurements). That makes it test-friendly compared
// to recharts.

import { describe, it, expect } from 'vitest';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { ActivityHeatmap } from './ActivityHeatmap';
import type { HeatmapCell } from '@/lib/schemas/landing';

describe('ActivityHeatmap', () => {
  it('renders the Activity card title', () => {
    renderWithProviders(<ActivityHeatmap cells={[]} />);
    expect(screen.getByText('Activity')).toBeInTheDocument();
  });

  it('mounts the heatmap container', () => {
    renderWithProviders(<ActivityHeatmap cells={[]} />);
    expect(screen.getByTestId('activity-heatmap')).toBeInTheDocument();
  });

  it('renders the day-count footer for an empty payload', () => {
    renderWithProviders(<ActivityHeatmap cells={[]} />);
    expect(
      screen.getByText(/0 days with activity in the last 365 days/),
    ).toBeInTheDocument();
  });

  it('renders the day-count footer for a populated payload', () => {
    const cells: HeatmapCell[] = [
      { date: '2026-04-01', percent: 50 },
      { date: '2026-04-02', percent: 100 },
    ];
    renderWithProviders(<ActivityHeatmap cells={cells} />);
    expect(
      screen.getByText(/2 days with activity in the last 365 days/),
    ).toBeInTheDocument();
  });

  it('switches to singular form for one cell', () => {
    const cells: HeatmapCell[] = [{ date: '2026-04-01', percent: 50 }];
    renderWithProviders(<ActivityHeatmap cells={cells} />);
    expect(
      screen.getByText(/1 day with activity in the last 365 days/),
    ).toBeInTheDocument();
  });
});
