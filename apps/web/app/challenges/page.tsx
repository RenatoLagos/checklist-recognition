// /challenges — challenges master list.
//
// Mirrors /habits state machine (see app/habits/page.tsx for the rationale
// on why this is a client component and not a server component).
//
//   - isPending  → grid of 6 skeleton cards matching the final card size so
//                  there's no layout shift when data arrives.
//   - isError    → inline destructive Card with normalizeApiError(err) +
//                  Retry button. Route error boundary is for unexpected
//                  crashes, not API failures.
//   - empty      → friendly "No challenges yet" card + primary CTA that
//                  opens the same CreateChallengeDialog used in the header.
//   - populated  → responsive grid of ChallengeCard links.

'use client';

import { AlertCircle } from 'lucide-react';

import { ChallengeCard } from '@/components/challenges/ChallengeCard';
import { CreateChallengeDialog } from '@/components/challenges/CreateChallengeDialog';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useChallenges } from '@/lib/api/hooks/useChallenges';

function SkeletonCard() {
  return (
    <div
      data-testid="challenge-skeleton"
      className="h-28 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

export default function ChallengesPage() {
  const { data, isPending, isError, error, refetch, isFetching } =
    useChallenges();

  return (
    <div className="flex flex-col gap-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            Challenges
          </h1>
          <p className="text-sm text-muted-foreground">
            Track multi-day habit challenges.
          </p>
        </div>
        <CreateChallengeDialog />
      </header>

      {isPending ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonCard key={i} />
          ))}
        </div>
      ) : isError ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-6">
            <div className="flex items-center gap-2 text-destructive">
              <AlertCircle className="size-4" aria-hidden />
              <p className="font-medium">Could not load challenges</p>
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
      ) : data.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <h2 className="font-heading text-lg font-medium">
              No challenges yet
            </h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              Start your first challenge to begin tracking a multi-day habit.
            </p>
            <CreateChallengeDialog
              trigger={<Button>Create your first challenge</Button>}
            />
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.map((challenge) => (
            <ChallengeCard key={challenge.id} challenge={challenge} />
          ))}
        </div>
      )}
    </div>
  );
}
