// EmptyChallengesState — placeholder card shown on the landing page when the
// user has zero challenges (and therefore zero per-challenge cards).
//
// CTA goes to `/habits` because the canonical "create your first thing" flow
// in v1 lives there: pick or create a template, then create a challenge that
// references it. The home page deliberately does NOT host the create-flow
// inline (M10 scope keeps `/habits` as the master list / create surface,
// home as the synthesis surface — see `milestones/m10-profile-landing`).

import Link from 'next/link';

import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';

export function EmptyChallengesState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
        <h2 className="font-heading text-lg font-medium">No challenges yet</h2>
        <p className="max-w-sm text-sm text-muted-foreground">
          Pick a habit template and start your first challenge — your home
          page will fill in with progress, streaks, and a daily activity map.
        </p>
        <Button asChild>
          <Link href="/habits">Go to Habits</Link>
        </Button>
      </CardContent>
    </Card>
  );
}
