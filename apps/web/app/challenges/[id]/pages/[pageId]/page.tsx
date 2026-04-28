// /challenges/[id]/pages/[pageId] — per-page detail (M4 Phase 5, tasks 5.1/5.3).
//
// State machine (mirrors the M3 habits/[id] and Phase 4 pages list):
//   - isPending (either usePage or useTemplate pending) → skeleton rows
//   - 404                                               → NotFound card
//   - isError (non-404)                                 → Alert + Retry
//   - populated                                         → header + item rows
//                                                         + danger zone
//
// The page DEPENDS on two queries:
//   - `usePage(pageId)`               — page_instance + embedded item_results
//   - `useTemplate(page.template_id)` — source of truth for item labels,
//                                       types, position_index, is_required.
//
// The template fetch is intentionally serial (kicks in once we know the
// page's `template_id`) to keep a single source of truth for item ordering.
// Item results are merged into a Map by `template_item_id` so each row has
// O(1) access to its saved value without re-scanning the array.
//
// Client component — every branch is React Query driven.

'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect, useMemo } from 'react';
import { AlertCircle } from 'lucide-react';

import { DeletePageButton } from '@/components/pages/DeletePageButton';
import { PageItemRow } from '@/components/pages/PageItemRow';
import { PageRenderButton } from '@/components/pages/PageRenderButton';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { usePage } from '@/lib/api/hooks/usePages';
import { ApiError, useTemplate } from '@/lib/api/hooks/useTemplate';
import type { components } from '@/lib/api/schema';
import { formatPageDateTitle } from '@/lib/datetime';
import { itemRendersOnIsoDate } from '@/lib/weekdays';

type ItemResultRead = components['schemas']['ItemResultRead'];

function toId(raw: string | string[] | undefined): string {
  if (!raw) return '';
  return Array.isArray(raw) ? (raw[0] ?? '') : raw;
}

function RowSkeleton() {
  return (
    <div
      data-testid="page-item-skeleton"
      className="h-20 animate-pulse rounded-lg bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

export default function PageDetailPage() {
  const params = useParams();
  const challengeId = toId(params?.id);
  const pageId = toId(params?.pageId);

  const pageQuery = usePage(pageId);
  // The template fetch is guarded on the page's template_id being present;
  // `useTemplate` bails early when id is empty (enabled: id.length > 0).
  const templateId = pageQuery.data?.template_id ?? '';
  const templateQuery = useTemplate(templateId);

  useEffect(() => {
    if (pageQuery.data?.iso_date) {
      const title = formatPageDateTitle(pageQuery.data.iso_date);
      document.title = `Day ${pageQuery.data.challenge_day} · ${title} · Daymark`;
    }
  }, [pageQuery.data?.challenge_day, pageQuery.data?.iso_date]);

  // Result lookup map (result-by-template_item_id). Recomputed whenever the
  // page payload changes; cost is negligible vs. scanning per render.
  const resultByItemId = useMemo(() => {
    const map = new Map<string, ItemResultRead>();
    const results = pageQuery.data?.item_results ?? [];
    for (const r of results) {
      map.set(r.template_item_id, r);
    }
    return map;
  }, [pageQuery.data?.item_results]);

  // --- Page 404 --------------------------------------------------------
  if (pageQuery.isError) {
    const status =
      pageQuery.error instanceof ApiError ? pageQuery.error.status : undefined;
    if (status === 404) {
      return (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <h2 className="font-heading text-lg font-medium">Page not found</h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              This page may have been deleted, or the link is wrong.
            </p>
            <Button asChild variant="outline">
              <Link href={`/challenges/${challengeId}/pages`}>
                Back to pages
              </Link>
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
            <p className="font-medium">Could not load page</p>
          </div>
          <p className="text-sm text-muted-foreground">
            {pageQuery.error instanceof Error
              ? pageQuery.error.message
              : 'Something went wrong. Please try again.'}
          </p>
          <Button
            variant="outline"
            onClick={() => pageQuery.refetch()}
            disabled={pageQuery.isFetching}
          >
            {pageQuery.isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </CardContent>
      </Card>
    );
  }

  // --- Loading state (either query pending) ----------------------------
  if (pageQuery.isPending || (!!templateId && templateQuery.isPending)) {
    return (
      <div className="flex flex-col gap-6">
        <div className="h-8 w-72 animate-pulse rounded bg-muted/60" />
        <div className="flex flex-col gap-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <RowSkeleton key={i} />
          ))}
        </div>
      </div>
    );
  }

  // --- Template error (page loaded, template failed) -------------------
  if (templateQuery.isError) {
    return (
      <Card>
        <CardContent className="flex flex-col items-start gap-3 py-6">
          <div className="flex items-center gap-2 text-destructive">
            <AlertCircle className="size-4" aria-hidden />
            <p className="font-medium">Could not load template</p>
          </div>
          <p className="text-sm text-muted-foreground">
            {templateQuery.error instanceof Error
              ? templateQuery.error.message
              : 'Something went wrong. Please try again.'}
          </p>
          <Button
            variant="outline"
            onClick={() => templateQuery.refetch()}
            disabled={templateQuery.isFetching}
          >
            {templateQuery.isFetching ? 'Retrying…' : 'Retry'}
          </Button>
        </CardContent>
      </Card>
    );
  }

  const page = pageQuery.data;
  const template = templateQuery.data;
  const items = template?.items ?? [];
  // Filter by both is_active (soft-deleted items) AND weekdays_mask
  // (per-day recurrence). The page's iso_date drives the weekday lookup,
  // not "today" — a Monday's page must show Monday items even if the
  // user opens it on a Wednesday.
  const activeItems = items
    .filter((i) => i.is_active && itemRendersOnIsoDate(i, page.iso_date))
    .sort((a, b) => a.position_index - b.position_index);
  const itemResultCount = page.item_results?.length ?? 0;
  const challengeTotal = page.challenge_total ?? 0;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            {template?.name ? (
              <>
                Template &middot; {template.name}{' '}
                <span className="text-muted-foreground/80">
                  (v{page.template_version})
                </span>
              </>
            ) : (
              <>Template v{page.template_version}</>
            )}
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            {formatPageDateTitle(page.iso_date)}
          </h1>
          <div className="mt-1 flex items-center gap-2">
            <Badge
              variant="secondary"
              aria-label={`day ${page.challenge_day}${
                challengeTotal ? ` of ${challengeTotal}` : ''
              }`}
            >
              Day {page.challenge_day}
              {challengeTotal ? ` / ${challengeTotal}` : ''}
            </Badge>
            <p className="text-sm text-muted-foreground">{page.iso_date}</p>
            <Badge variant="outline">
              {itemResultCount}/{activeItems.length} filled
            </Badge>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {/* PDF render/download — kept distinct from Delete (danger zone)
              per tasks 4.4 guidance: render lives with header actions.
              ``templateVariant`` is plumbed through so the picker modal
              opens highlighted on the user's last-used variant. */}
          <PageRenderButton
            page={page}
            challengeId={challengeId}
            templateVariant={templateQuery.data?.pdf_variant ?? undefined}
          />
          {/* M7 — scan-pipeline: only show when the page has been rendered
              (the QR has to be on a printed page for the scan to find it).
              Pre-render scans always fail with `qr_unknown_page`, so we
              gate the entry point. */}
          {page.pdf_file_path ? (
            <Button asChild variant="outline">
              <Link
                href={`/challenges/${challengeId}/pages/${page.id}/scan`}
                aria-label="Escanear página"
              >
                Escanear
              </Link>
            </Button>
          ) : null}
          <Button asChild variant="outline">
            <Link
              href={`/challenges/${challengeId}/pages`}
              aria-label="Back to pages list"
            >
              Back
            </Link>
          </Button>
        </div>
      </header>

      <section className="grid gap-3">
        <h2 className="sr-only">Items</h2>
        {activeItems.length === 0 ? (
          <Card>
            <CardContent className="flex flex-col items-center gap-2 py-10 text-center">
              <h3 className="font-heading text-base font-medium">
                No items in this template
              </h3>
              <p className="max-w-sm text-sm text-muted-foreground">
                The template has no active items to fill in.
              </p>
            </CardContent>
          </Card>
        ) : (
          activeItems.map((item) => (
            <PageItemRow
              key={item.id}
              pageId={page.id}
              item={item}
              result={resultByItemId.get(item.id)}
            />
          ))
        )}
      </section>

      <Separator />

      <section className="flex items-center justify-between">
        <div>
          <h2 className="font-heading text-base font-semibold">Danger zone</h2>
          <p className="text-sm text-muted-foreground">
            Deleting removes the page and all its entries.
          </p>
        </div>
        <DeletePageButton
          pageId={page.id}
          challengeId={challengeId}
          pageLabel={page.display_date}
          itemResultCount={itemResultCount}
        />
      </section>
    </div>
  );
}
