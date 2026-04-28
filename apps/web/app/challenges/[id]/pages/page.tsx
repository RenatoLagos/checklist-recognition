// /challenges/[id]/pages — per-challenge pages list (M4 Phase 4, task 4.1).
//
// Mirrors the /habits master-list state machine from M3:
//
//   - isPending (either usePages or useChallenge pending)  → skeleton grid
//   - isError (non-404)                                   → Alert + Retry
//   - challenge 404                                       → NotFound card
//   - empty pages                                         → CTA to create first
//   - populated                                           → responsive card grid
//
// The page DEPENDS ON `useChallenge(id)` because the "Add page for day N"
// Select needs `challenge.total_days` to compute the set of unused days, and
// the empty state needs to know whether total_days is zero/null (disabled CTA).
//
// Client component — every branch is React Query driven. Next's useParams()
// returns `string | string[] | undefined`; we coerce to a single string.

'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect, useMemo } from 'react';
import { AlertCircle } from 'lucide-react';

import { AutoGeneratePagesDialog } from '@/components/pages/AutoGeneratePagesDialog';
import { CreatePageDialog } from '@/components/pages/CreatePageDialog';
import { PageCard } from '@/components/pages/PageCard';
import { PdfBundleDownloadButton } from '@/components/pages/PdfBundleDownloadButton';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useChallenge } from '@/lib/api/hooks/useChallenge';
import { ApiError } from '@/lib/api/hooks/useTemplate';
import { usePages } from '@/lib/api/hooks/usePages';

function toId(raw: string | string[] | undefined): string {
  if (!raw) return '';
  return Array.isArray(raw) ? (raw[0] ?? '') : raw;
}

function SkeletonCard() {
  return (
    <div
      data-testid="page-skeleton"
      className="h-32 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

export default function ChallengePagesListPage() {
  const params = useParams();
  const challengeId = toId(params?.id);

  const challengeQuery = useChallenge(challengeId);
  const pagesQuery = usePages(challengeId);

  // Keep the browser tab title in sync with the challenge name.
  useEffect(() => {
    if (challengeQuery.data?.name) {
      document.title = `Pages · ${challengeQuery.data.name} · Daymark`;
    }
  }, [challengeQuery.data?.name]);

  const totalDays = challengeQuery.data?.total_days ?? 0;

  // Compute unused days once per render. `1..total_days` minus whatever the
  // pages list already instantiated. Sorted ASC so the Select lists them in
  // a predictable order.
  const unusedDays = useMemo(() => {
    if (!totalDays || !pagesQuery.data) return [];
    const used = new Set(pagesQuery.data.map((p) => p.challenge_day));
    const result: number[] = [];
    for (let d = 1; d <= totalDays; d++) {
      if (!used.has(d)) result.push(d);
    }
    return result;
  }, [totalDays, pagesQuery.data]);

  // Sorted-ASC copy for rendering (backend already orders by challenge_day
  // ASC, but we sort defensively in case the cache served stale rows).
  const sortedPages = useMemo(() => {
    if (!pagesQuery.data) return [];
    return [...pagesQuery.data].sort(
      (a, b) => a.challenge_day - b.challenge_day,
    );
  }, [pagesQuery.data]);

  // --- Challenge 404 ----------------------------------------------------
  if (challengeQuery.isError) {
    const status =
      challengeQuery.error instanceof ApiError
        ? challengeQuery.error.status
        : undefined;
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
            {challengeQuery.error instanceof Error
              ? challengeQuery.error.message
              : 'Something went wrong. Please try again.'}
          </p>
          <Button
            variant="outline"
            onClick={() => challengeQuery.refetch()}
            disabled={challengeQuery.isFetching}
          >
            {challengeQuery.isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </CardContent>
      </Card>
    );
  }

  // --- Loading (either query still pending) ----------------------------
  if (challengeQuery.isPending || pagesQuery.isPending) {
    return (
      <div className="flex flex-col gap-6">
        <div className="h-8 w-64 animate-pulse rounded bg-muted/60" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonCard key={i} />
          ))}
        </div>
      </div>
    );
  }

  // --- Pages list error (challenge loaded fine) ------------------------
  if (pagesQuery.isError) {
    return (
      <Card>
        <CardContent className="flex flex-col items-start gap-3 py-6">
          <div className="flex items-center gap-2 text-destructive">
            <AlertCircle className="size-4" aria-hidden />
            <p className="font-medium">Could not load pages</p>
          </div>
          <p className="text-sm text-muted-foreground">
            {pagesQuery.error instanceof Error
              ? pagesQuery.error.message
              : 'Something went wrong. Please try again.'}
          </p>
          <Button
            variant="outline"
            onClick={() => pagesQuery.refetch()}
            disabled={pagesQuery.isFetching}
          >
            {pagesQuery.isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </CardContent>
      </Card>
    );
  }

  const challenge = challengeQuery.data;
  const allDaysUsed = totalDays > 0 && unusedDays.length === 0;
  const noTotalDays = !totalDays || totalDays <= 0;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Challenge &middot; {challenge.total_days}{' '}
            {challenge.total_days === 1 ? 'day' : 'days'}
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            {challenge.name} · Pages
          </h1>
          <p className="text-sm text-muted-foreground">
            {sortedPages.length} of {totalDays || 0} days instantiated
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button asChild variant="outline">
            <Link href={`/challenges/${challengeId}`}>Back</Link>
          </Button>
          {/*
            "Download all" wires GET /challenges/{id}/pdf-bundle. The
            picker reuses the same PdfVariantPickerDialog the per-page
            "Generate PDF" flow uses — three card-style thumbnails for
            the design variants, one click → bulk render + concatenate
            + browser save. Disabled when no pages exist (the server
            would 404 anyway, but the disabled state communicates the
            empty-challenge case without making the user click first).
          */}
          <PdfBundleDownloadButton
            challengeId={challengeId}
            pageCount={sortedPages.length}
          />
          <AutoGeneratePagesDialog
            challengeId={challengeId}
            unusedDays={unusedDays}
            disabled={allDaysUsed || noTotalDays}
            disabledReason={
              noTotalDays
                ? 'Challenge has no total_days'
                : allDaysUsed
                  ? 'All days instantiated'
                  : undefined
            }
          />
          <CreatePageDialog
            challengeId={challengeId}
            unusedDays={unusedDays}
            disabled={allDaysUsed || noTotalDays}
            disabledReason={
              noTotalDays
                ? 'Challenge has no total_days'
                : allDaysUsed
                  ? 'All days instantiated'
                  : undefined
            }
          />
        </div>
      </header>

      {sortedPages.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <h2 className="font-heading text-lg font-medium">No pages yet</h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              Pick a day to start tracking. You can materialize any day from 1
              to {totalDays || '—'}.
            </p>
            <CreatePageDialog
              challengeId={challengeId}
              unusedDays={unusedDays}
              disabled={allDaysUsed || noTotalDays}
              disabledReason={
                noTotalDays
                  ? 'Challenge has no total_days'
                  : allDaysUsed
                    ? 'All days instantiated'
                    : undefined
              }
              trigger={<Button>Create your first page</Button>}
            />
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {sortedPages.map((page) => (
            <PageCard
              key={page.id}
              page={page}
              challengeId={challengeId}
              totalDays={totalDays}
            />
          ))}
        </div>
      )}
    </div>
  );
}
