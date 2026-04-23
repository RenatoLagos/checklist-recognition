// /habits — templates master list.
//
// This is the canonical home of the app. States the page handles explicitly:
//
//   - isPending  → a grid of 6 skeleton cards that match the final card size
//                  so there's zero layout shift when data arrives.
//   - isError    → inline destructive Alert with the normalized server
//                  message + a Retry button that calls `refetch()`. This is
//                  on purpose NOT the route error boundary — the error
//                  boundary is for unexpected crashes, not API failures.
//   - empty      → friendly "No templates yet" card with a primary CTA that
//                  opens the same CreateTemplateDialog used in the header.
//   - populated  → responsive grid of TemplateCard links.
//
// The page is a client component because every state depends on a React
// Query hook. No server component wrapper — the list is user-specific so
// SSR hydration would add complexity (cookie forwarding) with zero win.

'use client';

import { AlertCircle } from 'lucide-react';

import { CreateTemplateDialog } from '@/components/templates/CreateTemplateDialog';
import { TemplateCard } from '@/components/templates/TemplateCard';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useTemplates } from '@/lib/api/hooks/useTemplates';

function SkeletonCard() {
  return (
    <div
      data-testid="template-skeleton"
      className="h-28 animate-pulse rounded-xl bg-muted/60 ring-1 ring-foreground/10"
    />
  );
}

export default function HabitsPage() {
  const { data, isPending, isError, error, refetch, isFetching } =
    useTemplates();

  return (
    <div className="flex flex-col gap-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            Habits
          </h1>
          <p className="text-sm text-muted-foreground">
            Printable habit tracker templates.
          </p>
        </div>
        <CreateTemplateDialog />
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
              <p className="font-medium">Could not load templates</p>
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
              No templates yet
            </h2>
            <p className="max-w-sm text-sm text-muted-foreground">
              Create your first template to start laying out a printable habit
              tracker.
            </p>
            <CreateTemplateDialog
              trigger={<Button>Create your first template</Button>}
            />
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {data.map((template) => (
            <TemplateCard key={template.id} template={template} />
          ))}
        </div>
      )}
    </div>
  );
}
