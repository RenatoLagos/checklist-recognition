// /challenges/[id]/pages/[pageId] route error boundary (M4 Phase 5, task 5.6).
//
// Mirror of app/challenges/[id]/error.tsx — one segment deep so a crash here
// doesn't take out the pages list. API failures (404, 5xx) are already
// handled on the page with NotFound / Alert + Retry.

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

export default function PageDetailError({ error, reset }: Props) {
  useEffect(() => {
    console.error('[/challenges/[id]/pages/[pageId]] unhandled error', error);
  }, [error]);

  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-3 py-6">
        <div className="flex items-center gap-2 text-destructive">
          <AlertCircle className="size-4" aria-hidden />
          <p className="font-medium">Something went wrong on this page</p>
        </div>
        <p className="text-sm text-muted-foreground">
          An unexpected error interrupted this page. You can try again, or go
          back to the pages list.
        </p>
        <div className="flex items-center gap-2">
          <Button type="button" onClick={reset}>
            Try again
          </Button>
          <Button asChild variant="outline">
            <Link href="/challenges">Back to challenges</Link>
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
