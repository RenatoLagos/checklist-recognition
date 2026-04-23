// /habits/[id] route error boundary (Phase 6, task 6.3).
//
// See app/habits/error.tsx for the rationale. This one sits one segment
// deeper so a crash in the detail page doesn't take out the master list —
// the user can still navigate back via the AppShell nav.
//
// API failures (404, 5xx) are handled inline on the page with NotFound /
// Alert + Retry; this boundary is for unexpected throws only.

'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import { AlertCircle } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';

type Props = {
  error: Error & { digest?: string };
  reset: () => void;
};

export default function TemplateDetailError({ error, reset }: Props) {
  useEffect(() => {
    console.error('[/habits/[id]] unhandled error', error);
  }, [error]);

  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-3 py-6">
        <div className="flex items-center gap-2 text-destructive">
          <AlertCircle className="size-4" aria-hidden />
          <p className="font-medium">Something went wrong on this template</p>
        </div>
        <p className="text-sm text-muted-foreground">
          An unexpected error interrupted this page. You can try again, or go
          back to your habits list.
        </p>
        <div className="flex items-center gap-2">
          <Button type="button" onClick={reset}>
            Try again
          </Button>
          <Button asChild variant="outline">
            <Link href="/habits">Back to habits</Link>
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
