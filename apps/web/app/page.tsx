// Daymark home — `/`. The user's profile-style landing (M10).
//
// Pre-M10 this route was a server-side redirect to `/habits`. M10 replaces
// that with a real synthesis surface: a profile header, the per-challenge
// cards, and a calendar-heatmap placeholder. The redirect is gone — the
// app's home is now an actual page.
//
// States we handle explicitly (mirrors the /habits pattern):
//   - isPending  → header + cards skeletons that match the final layout so
//                  layout shift on data arrival is minimal.
//   - isError    → inline destructive Alert with the normalized server
//                  message + a Retry button calling `refetch()`. Stays at
//                  page-level (NOT the route error boundary) because API
//                  failures are recoverable / expected; the boundary is for
//                  unexpected crashes.
//   - empty      → <ChallengeList /> renders <EmptyChallengesState /> when
//                  the BE returns no challenges. The header still renders
//                  with the user's profile + zeroed stats.
//   - populated  → <ProfileHeader /> + <ChallengeList /> + <ActivityHeatmap />
//
// Why a client component:
//   The page is React-Query-driven end-to-end. SSR'ing the landing payload
//   would require cookie-forwarding plumbing AND would shift the loading-state
//   problem to the server (slow first byte) — neither is an M10 priority.

'use client';

import { AlertCircle } from 'lucide-react';

import { ActivityHeatmap } from '@/components/landing/ActivityHeatmap';
import { ChallengeList } from '@/components/landing/ChallengeList';
import { ProfileHeader } from '@/components/landing/ProfileHeader';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useLanding } from '@/lib/api/hooks/useLanding';

function HeaderSkeleton() {
  return (
    <div
      data-testid="landing-header-skeleton"
      className="h-32 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

function ChallengeCardSkeleton() {
  return (
    <div
      data-testid="landing-challenge-skeleton"
      className="h-44 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

function HeatmapSkeleton() {
  return (
    <div
      data-testid="landing-heatmap-skeleton"
      className="h-48 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

export default function HomePage() {
  const { data, isPending, isError, error, refetch, isFetching } = useLanding();

  if (isPending) {
    return (
      <div className="flex flex-col gap-6">
        <HeaderSkeleton />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <ChallengeCardSkeleton key={i} />
          ))}
        </div>
        <HeatmapSkeleton />
      </div>
    );
  }

  if (isError) {
    return (
      <Card>
        <CardContent className="flex flex-col items-start gap-3 py-6">
          <div className="flex items-center gap-2 text-destructive">
            <AlertCircle className="size-4" aria-hidden />
            <p className="font-medium">Could not load your home page</p>
          </div>
          <p className="text-sm text-muted-foreground">
            {error instanceof Error
              ? error.message
              : 'Something went wrong. Please try again.'}
          </p>
          <Button
            variant="outline"
            onClick={() => refetch()}
            disabled={isFetching}
          >
            {isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <ProfileHeader profile={data.profile} stats={data.global_stats} />
      <ChallengeList challenges={data.challenges} heatmap={data.heatmap} />
      <ActivityHeatmap cells={data.heatmap} />
    </div>
  );
}
