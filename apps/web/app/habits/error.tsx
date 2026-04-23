// /habits route error boundary (Phase 6, task 6.3).
//
// Next 15 App Router renders this when an UNEXPECTED throw escapes the tree.
// API failures are already handled inline on the page (see app/habits/page.tsx)
// with a destructive Alert + Retry — those never bubble here. This boundary
// catches genuine crashes: a bad ref, a render-time throw, a component bug.
//
// Contract (Next.js):
//   - Must be a client component ('use client').
//   - Receives { error, reset }; calling reset() re-renders the segment.
//   - We log to console so devs get the original stack in dev.
//
// Copy intentionally generic — we don't surface the raw Error.message to
// end users (it can leak internals); we show "Something went wrong" and
// give them a recovery path.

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

export default function HabitsError({ error, reset }: Props) {
  useEffect(() => {
    // Surface in dev tools. Production builds keep the user-facing card.
    console.error('[/habits] unhandled error', error);
  }, [error]);

  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-3 py-6">
        <div className="flex items-center gap-2 text-destructive">
          <AlertCircle className="size-4" aria-hidden />
          <p className="font-medium">Something went wrong on Habits</p>
        </div>
        <p className="text-sm text-muted-foreground">
          An unexpected error interrupted this page. You can try again, or go
          back to the habits list.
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
