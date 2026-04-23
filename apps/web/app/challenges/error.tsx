// /challenges route error boundary (Phase 6, task 6.3).
//
// Mirror of app/habits/error.tsx — catches unexpected throws that escape the
// challenges master list tree. API failures render inline on the page.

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

export default function ChallengesError({ error, reset }: Props) {
  useEffect(() => {
    console.error('[/challenges] unhandled error', error);
  }, [error]);

  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-3 py-6">
        <div className="flex items-center gap-2 text-destructive">
          <AlertCircle className="size-4" aria-hidden />
          <p className="font-medium">Something went wrong on Challenges</p>
        </div>
        <p className="text-sm text-muted-foreground">
          An unexpected error interrupted this page. You can try again, or go
          back to the challenges list.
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
