// Hook test — useLanding() integrates with fetch + Zod parse + React Query +
// MSW v2. We render a tiny consumer component (rather than renderHook) so the
// QueryClientProvider wrapper from `renderWithProviders` is in scope and the
// hook resolves through its real pipeline.
//
// MSW handler URLs are SAME-ORIGIN absolute (`http://localhost/api/v1/...`) —
// matches the project's vitest.setup pattern (D6 / Request constructor patch).

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { useLanding } from '@/lib/api/hooks/useLanding';
import { server } from '../../../vitest.setup';

const SAMPLE_PAYLOAD = {
  profile: {
    display_name: 'Test User',
    avatar_url: null,
    bio: null,
  },
  global_stats: {
    total_challenges: 1,
    completed_count: 0,
    in_progress_count: 1,
    best_streak_ever: 5,
  },
  challenges: [
    {
      id: '11111111-1111-1111-1111-111111111111',
      name: 'Agua 30',
      status: 'active',
      progress_percent: 50,
      current_streak: 5,
      start_date: '2026-04-01',
      end_date: null,
      total_days: 30,
    },
  ],
  heatmap: [{ date: '2026-04-25', percent: 100 }],
};

function LandingProbe() {
  const query = useLanding();
  if (query.isPending) return <div>loading</div>;
  if (query.isError) return <div>error: {query.error.message}</div>;
  return (
    <div>
      <span>name:{query.data?.profile.display_name}</span>
      <span>count:{query.data?.challenges.length}</span>
      <span>streak:{query.data?.global_stats.best_streak_ever}</span>
    </div>
  );
}

describe('useLanding', () => {
  it('resolves through fetch + Zod + RQ pipeline and renders the parsed payload', async () => {
    server.use(
      http.get('*/api/v1/landing', () =>
        HttpResponse.json(SAMPLE_PAYLOAD),
      ),
    );

    renderWithProviders(<LandingProbe />);

    expect(await screen.findByText('name:Test User')).toBeInTheDocument();
    expect(screen.getByText('count:1')).toBeInTheDocument();
    expect(screen.getByText('streak:5')).toBeInTheDocument();
  });

  it('surfaces a parse error when the BE returns an invalid shape', async () => {
    server.use(
      http.get('*/api/v1/landing', () =>
        HttpResponse.json({
          // Missing required keys — Zod should reject.
          profile: { display_name: 'oops' },
        }),
      ),
    );

    renderWithProviders(<LandingProbe />);

    expect(await screen.findByText(/^error:/)).toBeInTheDocument();
  });

  it('surfaces a normalized error when the BE returns 500', async () => {
    server.use(
      http.get('*/api/v1/landing', () =>
        HttpResponse.json(
          { detail: 'aggregation crashed' },
          { status: 500 },
        ),
      ),
    );

    renderWithProviders(<LandingProbe />);

    expect(
      await screen.findByText(/aggregation crashed/),
    ).toBeInTheDocument();
  });
});
