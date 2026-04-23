// /challenges/[id] — challenge detail + metadata edit + status FSM + delete.
//
// State machine mirrors /habits/[id] (see app/habits/[id]/page.tsx):
//   - isPending          → full-page skeleton (header + form placeholders)
//   - 404                → NotFound card with back link (NOT the generic
//                          error boundary; route still exists, entity does
//                          not)
//   - isError (non-404)  → destructive Alert card with normalizeApiError(err)
//                          + Retry button
//   - data               → header (name + badge) + metadata form + status
//                          transitions + danger zone (delete)
//
// Client component because every state depends on React Query. Next's
// useParams() returns `string | string[] | undefined`; we coerce to a single
// string — an array segment would have 404'd at the router before we got
// here anyway.

'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect } from 'react';
import { AlertCircle } from 'lucide-react';

import { ChallengeMetadataForm } from '@/components/challenges/ChallengeMetadataForm';
import { ChallengeStatusBadge } from '@/components/challenges/ChallengeStatusBadge';
import { DeleteChallengeButton } from '@/components/challenges/DeleteChallengeButton';
import { StatusTransitionButtons } from '@/components/challenges/StatusTransitionButtons';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { useChallenge } from '@/lib/api/hooks/useChallenge';
import { usePages } from '@/lib/api/hooks/usePages';
import { ApiError } from '@/lib/api/hooks/useTemplate';
import type { ChallengeStatus } from '@/lib/schemas/challenge';

function toId(raw: string | string[] | undefined): string {
  if (!raw) return '';
  return Array.isArray(raw) ? (raw[0] ?? '') : raw;
}

function DetailSkeleton() {
  return (
    <div className="grid gap-6">
      <div className="h-8 w-48 animate-pulse rounded bg-muted/60" />
      <div className="grid gap-3">
        <div className="h-9 animate-pulse rounded bg-muted/60" />
        <div className="h-9 animate-pulse rounded bg-muted/60" />
        <div className="h-9 animate-pulse rounded bg-muted/60" />
      </div>
      <div className="h-6 w-32 animate-pulse rounded bg-muted/60" />
      <div className="grid gap-3">
        <div className="h-10 w-40 animate-pulse rounded bg-muted/60" />
      </div>
    </div>
  );
}

export default function ChallengeDetailPage() {
  const params = useParams();
  const id = toId(params?.id);
  const { data, isPending, isError, error, refetch, isFetching } =
    useChallenge(id);
  // Progress indicator — runs in parallel with useChallenge; tolerates its
  // own failure (we fall back to the prior "Instantiate a day…" copy rather
  // than blocking the whole page for the pages count).
  const pagesQuery = usePages(id);

  // Update document.title once data arrives so the browser tab reflects the
  // actual challenge name. The segment layout provides the SSR fallback.
  useEffect(() => {
    if (data?.name) {
      document.title = `${data.name} · Daymark`;
    }
  }, [data?.name]);

  if (isPending) {
    return <DetailSkeleton />;
  }

  if (isError) {
    const status = error instanceof ApiError ? error.status : undefined;
    if (status === 404) {
      return (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <h2 className="font-heading text-lg font-medium">
              Challenge not found
            </h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              This challenge may have been deleted, or the link is wrong.
            </p>
            <Button asChild variant="outline">
              <Link href="/challenges">Back to challenges</Link>
            </Button>
          </CardContent>
        </Card>
      );
    }
    return (
      <Card>
        <CardContent className="flex flex-col items-start gap-3 py-6">
          <div className="flex items-center gap-2 text-destructive">
            <AlertCircle className="size-4" aria-hidden />
            <p className="font-medium">Could not load challenge</p>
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

  const currentStatus = data.status as ChallengeStatus;

  return (
    <div className="grid gap-8">
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Challenge &middot; {data.total_days}{' '}
            {data.total_days === 1 ? 'day' : 'days'}
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            {data.name}
          </h1>
          <div className="mt-1 flex items-center gap-2">
            <ChallengeStatusBadge status={currentStatus} />
            <p className="text-sm text-muted-foreground">
              {data.start_date}
              {' → '}
              {data.end_date ?? 'ongoing'}
            </p>
          </div>
        </div>
        <Button asChild variant="outline">
          <Link href="/challenges">Back</Link>
        </Button>
      </header>

      <section className="grid gap-4">
        <h2 className="font-heading text-lg font-semibold tracking-tight">
          Metadata
        </h2>
        <ChallengeMetadataForm challenge={data} />
      </section>

      <Separator />

      {/* M4 Phase 5 (task 5.5): quick nav + progress indicator. */}
      <section className="flex items-center justify-between gap-2">
        <div>
          <h2 className="font-heading text-lg font-semibold tracking-tight">
            Pages
          </h2>
          <p className="text-sm text-muted-foreground">
            {pagesQuery.isPending
              ? 'Counting instantiated days…'
              : pagesQuery.isError
                ? 'Instantiate a day to start tracking entries.'
                : `${pagesQuery.data?.length ?? 0} of ${data.total_days} days instantiated.`}
          </p>
        </div>
        <Button asChild>
          <Link href={`/challenges/${data.id}/pages`}>View pages</Link>
        </Button>
      </section>

      <Separator />

      <section className="grid gap-4">
        <div>
          <h2 className="font-heading text-lg font-semibold tracking-tight">
            Status
          </h2>
          <p className="text-sm text-muted-foreground">
            Active challenges can be marked completed or abandoned. Terminal
            statuses cannot change.
          </p>
        </div>
        <StatusTransitionButtons
          challengeId={data.id}
          currentStatus={currentStatus}
        />
      </section>

      <Separator />

      <section className="flex items-center justify-between">
        <div>
          <h2 className="font-heading text-base font-semibold">Danger zone</h2>
          <p className="text-sm text-muted-foreground">
            Deleting removes the challenge from your list.
          </p>
        </div>
        <DeleteChallengeButton
          challengeId={data.id}
          challengeLabel={data.name}
        />
      </section>
    </div>
  );
}
