// /habits/[id] — template detail + item CRUD.
//
// State machine (per Phase 3 design, obs #289):
//   - isPending          → full-page skeleton (metadata placeholder + items)
//   - 404                → NotFound card with a back link (NOT the generic
//                          error boundary; route still exists, entity does
//                          not)
//   - isError (non-404)  → destructive Alert card with normalizeApiError(err)
//                          + Retry button
//   - data               → metadata form + items section + delete template
//
// The page is a client component because every state depends on React Query.
// `useParams()` returns `string | string[] | undefined` because it can't
// statically know the segment shape, so we coerce down to a single string —
// Next's router would have 404'd already for an array segment here.

'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useEffect } from 'react';
import { AlertCircle } from 'lucide-react';

import { DeleteTemplateButton } from '@/components/templates/DeleteTemplateButton';
import { TemplateItemsList } from '@/components/templates/TemplateItemsList';
import { TemplateMetadataForm } from '@/components/templates/TemplateMetadataForm';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import { ApiError, useTemplate } from '@/lib/api/hooks/useTemplate';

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
        <div className="h-24 animate-pulse rounded-lg bg-muted/60" />
        <div className="h-24 animate-pulse rounded-lg bg-muted/60" />
      </div>
    </div>
  );
}

export default function TemplateDetailPage() {
  const params = useParams();
  const id = toId(params?.id);
  const { data, isPending, isError, error, refetch, isFetching } =
    useTemplate(id);

  // Update document.title once data arrives so the browser tab reflects the
  // actual template name. The segment layout provides the SSR fallback.
  useEffect(() => {
    if (data?.title) {
      document.title = `${data.title} · Daymark`;
    }
  }, [data?.title]);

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
              Template not found
            </h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              This template may have been deleted, or the link is wrong.
            </p>
            <Button asChild variant="outline">
              <Link href="/habits">Back to habits</Link>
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
            <p className="font-medium">Could not load template</p>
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
    <div className="grid gap-8">
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Template &middot; v{data.version}
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            {data.title}
          </h1>
          <p className="text-sm text-muted-foreground">{data.name}</p>
        </div>
        <Button asChild variant="outline">
          <Link href="/habits">Back</Link>
        </Button>
      </header>

      <section className="grid gap-4">
        <h2 className="font-heading text-lg font-semibold tracking-tight">
          Metadata
        </h2>
        <TemplateMetadataForm template={data} />
      </section>

      <Separator />

      <TemplateItemsList templateId={data.id} items={data.items} />

      <Separator />

      <section className="flex items-center justify-between">
        <div>
          <h2 className="font-heading text-base font-semibold">Danger zone</h2>
          <p className="text-sm text-muted-foreground">
            Deleting removes the template from your list.
          </p>
        </div>
        <DeleteTemplateButton
          templateId={data.id}
          templateLabel={data.title}
        />
      </section>
    </div>
  );
}
